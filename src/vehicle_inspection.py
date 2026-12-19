"""Part-crop classification contracts. Vehicle YOLO weights do NOT supply these attributes."""
import hashlib
import json
import math
from pathlib import Path
from src.vision import ROOT, write_json

TASKS={
 'tires':dict(title='Tyre season',classes=['summer','winter','allseason'],view='Close-up of tread and readable sidewall; vehicle body is insufficient'),
 'fog_lights':dict(title='Front fog lamps',classes=['absent','present_off','present_on'],view='Unobstructed front bumper; distinguish fog lamps from daytime running lamps'),
 'windshield':dict(title='Windshield condition',classes=['intact','damaged'],view='Sharp close-up of the entire windshield; reflections and unseen areas can hide damage')}


def classify_crop(crop,task,model_dir=None):
    if task not in TASKS:raise ValueError('Unknown inspection task')
    import cv2
    h,w=crop.shape[:2]
    quality=dict(width=w,height=h,blur_score=round(float(cv2.Laplacian(cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY),cv2.CV_64F).var()),2))
    def unknown(reason):return dict(label='unknown',reason=reason,confidence=None,quality=quality)
    if min(h,w)<96:return unknown('Part crop is smaller than 96 pixels; detail is insufficient')
    if quality['blur_score']<20:return unknown('Part crop is too blurred')
    folder=Path(model_dir or ROOT/'models/inspection')/task
    if not (folder/'model.json').is_file():return unknown('No trained, evaluated attribute model installed')
    metadata=json.loads((folder/'model.json').read_text())
    if metadata.get('task')!=task or set(metadata.get('classes',[]))!=set(TASKS[task]['classes']):
        return unknown('Installed model has incompatible task/classes')
    weights=folder/'best.pt'
    if not weights.is_file():return unknown('Trained weights are missing')
    if hashlib.sha256(weights.read_bytes()).hexdigest()!=metadata.get('sha256'):
        return unknown('Weight hash differs from model manifest')
    from ultralytics import YOLO
    prediction=YOLO(str(weights)).predict(crop,device='cpu',imgsz=224,verbose=False)[0]
    if prediction.probs is None:return unknown('Installed model is not a crop classifier')
    scores={prediction.names[i]:float(p) for i,p in enumerate(prediction.probs.data.cpu().tolist())}
    if set(scores)!=set(TASKS[task]['classes']):return unknown('Classifier output classes do not match task')
    label=max(scores,key=scores.get);confidence=scores[label]
    ordered=sorted(scores.values(),reverse=True)
    if confidence<metadata.get('confidence_threshold',.85) or ordered[0]-ordered[1]<.20:
        return unknown('Low confidence or ambiguous classes; manual review required')
    return dict(label=label,confidence=confidence,quality=quality,scores=scores,model_sha256=metadata['sha256'],
                validation=metadata.get('held_out_evaluation'),reason='Model estimate on manually selected visible part; not a safety certificate')


def inspect_frame(video,time_s,regions,out,model_dir=None):
    import cv2
    if not isinstance(time_s,(int,float)) or isinstance(time_s,bool) or not math.isfinite(time_s) or time_s<0:
        raise ValueError('Invalid frame time')
    if not isinstance(regions,dict) or set(regions)-set(TASKS):raise ValueError('Unknown part region')
    for rect in regions.values():
        if not isinstance(rect,list) or len(rect)!=4 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=1 for v in rect) or rect[0]>=rect[2] or rect[1]>=rect[3]:raise ValueError('Use a normalized nonempty part rectangle')
    cap=cv2.VideoCapture(str(video))
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC,time_s*1000);ok,frame=cap.read()
        if not ok:raise ValueError('Cannot decode this frame')
    finally:cap.release()
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    cv2.imwrite(str(out/'frame.jpg'),frame);h,w=frame.shape[:2];answers={}
    for task in TASKS:
        if task not in regions:answers[task]=dict(label='unknown',reason='Select a close-up region for this part',confidence=None);continue
        x,y,r,b=regions[task];crop=frame[int(y*h):int(b*h),int(x*w):int(r*w)]
        if not crop.size:raise ValueError('Crop is empty')
        cv2.imwrite(str(out/(task+'.jpg')),crop)
        answers[task]=classify_crop(crop,task,model_dir)
    result=dict(time_s=time_s,regions=regions,attributes=answers,scope='Vehicle part inspection; separate from intersection signal control',
        warning='Unknown does not mean intact/absent/summer. No trained attribute weights ship by default.')
    write_json(out/'inspection.json',result)
    return result
