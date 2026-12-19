"""Offline vehicle tracking, visible damage localization and conditional severity.

Every box comes from a model. Catalog descriptions never become predictions.
No healthy class is inferred from missing boxes, and this never changes lights.
"""
import argparse
from collections import Counter, deque
import hashlib
import json
import math
from pathlib import Path
import subprocess
import time
from src.vision import ROOT, write_json, sha
from src.damage_detection import active_model_folder, assess_damage
from src.damage_severity import assess_severity, severity_manifest

PUBLIC = ROOT/'artifacts/damage-video-sources'
CATALOG = ROOT/'vision/damage-sources.json'


def catalog():
    return json.loads(CATALOG.read_text()) if CATALOG.is_file() else {}


def source_video(key):
    sources = catalog()
    if not isinstance(key,str) or key not in sources:
        raise ValueError('Choose a listed damage video or attach your own')
    source = sources[key]
    filename = source['filename']
    if Path(filename).name != filename:
        raise ValueError('Invalid catalog filename')
    path = PUBLIC/filename
    if not path.is_file():
        raise ValueError('The public clip is not installed. Run fetch_damage_videos.py.')
    if source.get('sha256') and sha(path) != source['sha256']:
        raise ValueError('Public video checksum mismatch')
    return path, dict(source, id=key)


def global_damage_box(local, vehicle):
    x,y,r,b = vehicle
    a,c,d,e = local
    return [x+a*(r-x), y+c*(b-y), x+d*(r-x), y+e*(b-y)]


class DamageHistory:
    """Two proposals in the last three sampled observations, no truth claims."""
    def __init__(self):
        self.values = {}

    def update(self, track, t, present):
        previous, window = self.values.get(track, (-math.inf, deque(maxlen=3)))
        if t-previous > 2:
            window = deque(maxlen=3)
        window.append(bool(present)); self.values[track] = t, window
        return bool(present and sum(window) >= 2)


def aggregate_severity(votes):
    """A tie or a weak majority is unknown, not the more dramatic class."""
    if not votes:return 'unknown'
    ordered=sorted(votes,key=votes.get,reverse=True)
    best=ordered[0];total=sum(votes.values())
    if votes[best]<2 or votes[best]/total<.6:return 'unknown'
    return best


def vehicle_tracker(sample_fps):
    from types import SimpleNamespace
    from third_party.bytetrack.byte_tracker import BYTETracker
    return BYTETracker(SimpleNamespace(track_high_thresh=.25,track_low_thresh=.1,
        new_track_thresh=.25,track_buffer=max(1,round(3*sample_fps)),match_thresh=.8,fuse_score=True))


def vehicle_observations(detector,frame,tracker,index):
    """Retain unconfirmed detections; absence of a track ID is not no vehicle."""
    from src.onnx_yolo import Boxes
    prediction=detector.predict(frame,classes=[2,3,5,7],device='cpu',imgsz=640,
        conf=.1,agnostic_nms=True,verbose=False)[0]
    boxes=prediction.boxes
    if boxes is None:return []
    raw=Boxes(boxes.xyxy.cpu().tolist(),boxes.conf.cpu().tolist(),boxes.cls.cpu().tolist())
    active=tracker.update(raw,img=frame)
    ids={int(row[-1]):int(row[4]) for row in active}
    observations=[]
    for n,(xy,score,cls) in enumerate(zip(raw.xyxy.tolist(),raw.conf.tolist(),raw.cls.tolist())):
        if n not in ids and score<.25:continue
        observations.append(dict(xy=xy,score=score,cls=int(cls),
            id=ids.get(n,-(index*1000+n+1)),tracked=n in ids))
    return sorted(observations,key=lambda r:(r['xy'][2]-r['xy'][0])*(r['xy'][3]-r['xy'][1]),reverse=True)


def inspect_vehicle(frame,xy,identity,vehicle_class,confidence,tracked=True):
    h,w=frame.shape[:2]
    x,y,r,b=[max(0,min(w if i%2==0 else h,int(v))) for i,v in enumerate(xy)]
    if r<=x or b<=y:return None
    crop=frame[y:b,x:r]
    if vehicle_class in {'car','photo subject'}:
        damage=assess_damage(crop)
        evaluation=assess_severity(crop,damage['findings'])
    else:
        damage=dict(findings=[],status='unknown',reason='Vehicle detected; damage/severity training covers passenger cars, not this class')
        evaluation=dict(label='unknown',scores={},confidence=None,accepted=False,reason=damage['reason'])
    box=[x/w,y/h,r/w,b/h]
    return dict(id=identity,tracked=tracked,vehicle_class=vehicle_class,vehicle_confidence=confidence,
        box=box,findings=[dict(f,box=global_damage_box(f['box'],box)) for f in damage['findings']],
        damage_status=damage['status'],quality=damage.get('quality'),reason=damage['reason'],
        severity=evaluation,repeat_evidence=False)


def inspection_diagnostics(frames):
    cars=[c for f in frames for c in f['vehicles']]
    return dict(vehicle_observations=len(cars),frames_without_vehicles=sum(not f['vehicles'] for f in frames),
        untracked_observations=sum(c.get('tracked') is False for c in cars),
        assessable_observations=sum(c.get('quality',{}).get('assessable',False) for c in cars if c.get('quality')),
        abstention_reasons=dict(Counter(c['reason'] for c in cars if c['damage_status']=='unknown')),
        omitted_observations=sum(f.get('omitted_vehicles',0) for f in frames))


def paint(frame, vehicles):
    import cv2
    out = frame.copy(); h,w = frame.shape[:2]
    for car in vehicles:
        severity = car['severity']['label']; found = bool(car['findings'])
        colour = {'light':(170,190,60),'medium':(40,170,245),'severe':(110,70,230)}.get(severity,(190,150,120))
        box = [int(v*(w if i%2==0 else h)) for i,v in enumerate(car['box'])]
        cv2.rectangle(out, tuple(box[:2]), tuple(box[2:]), colour, 2)
        caption = (f"PHOTO #{car['id']} " if car.get('photo_subject') else f"#{car['id']} " if car.get('tracked',True) else 'UNTRACKED ') + ('DAMAGE CANDIDATE' if found else 'not confirmed')
        if found and severity != 'unknown': caption += ' / '+severity.upper()
        cv2.rectangle(out,(box[0], max(0,box[1]-25)),(min(w,box[0]+len(caption)*8+12),box[1]),colour,-1)
        cv2.putText(out,caption,(box[0]+4,max(14,box[1]-7)),cv2.FONT_HERSHEY_SIMPLEX,.42,(255,255,255),1,cv2.LINE_AA)
        for finding in car['findings']:
            xy = [int(v*(w if i%2==0 else h)) for i,v in enumerate(finding['box'])]
            cv2.rectangle(out,tuple(xy[:2]),tuple(xy[2:]),(210,80,220),2)
            cv2.putText(out,f"{finding['label']} {finding['confidence']:.2f}",(xy[0],max(14,xy[1]-4)),cv2.FONT_HERSHEY_SIMPLEX,.4,(230,100,240),1,cv2.LINE_AA)
        plate=car.get('plate',{})
        if plate.get('observed_in_current_frame') and plate.get('box'):
            xy=[int(v*(w if i%2==0 else h)) for i,v in enumerate(plate['box'])]
            cv2.rectangle(out,tuple(xy[:2]),tuple(xy[2:]),(150,205,65),2)
            cv2.putText(out,'OCR: '+(plate.get('text') or plate.get('candidate_text') or '?'),(xy[0],max(16,xy[1]-5)),cv2.FONT_HERSHEY_SIMPLEX,.5,(150,205,65),2,cv2.LINE_AA)
    return out


def process_damage_video(video, out, source, max_seconds=15, sample_fps=2):
    import cv2
    from src.inference_backend import yolo_class,configure_threads,runtime_info,ffmpeg_threads,video_capture,release_runtime
    YOLO=yolo_class()
    from src.number_plates import read_plates,match_plate,consensus,manifest as plate_manifest
    if isinstance(max_seconds,bool) or not isinstance(max_seconds,(int,float)) or not math.isfinite(max_seconds) or not 1<=max_seconds<=60:
        raise ValueError('Choose 1–60 seconds for an offline damage run')
    if sample_fps not in {2,3,5}:
        raise ValueError('Choose a supported sampling frequency')
    configure_threads()
    video, out = Path(video), Path(out)
    if not out.resolve().is_relative_to((ROOT/'artifacts').resolve()):
        raise ValueError('Save damage runs inside this project artifacts directory for local review exports')
    out.mkdir(parents=True,exist_ok=False)
    status = lambda **kw:write_json(out/'status.json',kw)
    status(state='processing',progress=0,message='Preparing the sampled video clip…')
    started = time.monotonic()
    with (out/'encode.log').open('w') as log:
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y',*ffmpeg_threads(),'-i',str(video.resolve()),
            '-t',str(max_seconds),'-an','-vf',f"fps={sample_fps},scale='min(1920,iw)':-2",'-r',str(sample_fps),
            '-c:v','libx264','-crf','21','-preset','fast','-movflags','+faststart',*ffmpeg_threads(),str(out/'video.mp4')],
            stdout=subprocess.DEVNULL,stderr=log,check=True,timeout=180)
    status(state='processing',progress=0,message='Loading vehicle, damage, severity and number-plate models…')
    cap = video_capture(out/'video.mp4')
    fps = cap.get(cv2.CAP_PROP_FPS); total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    w,h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if not cap.isOpened() or not 0<fps<=120 or total<1:
        cap.release();raise ValueError('The video could not be decoded')
    detector = YOLO(str(ROOT/'models/yolo11n.pt'))
    tracker=vehicle_tracker(sample_fps)
    localizer_manifest = json.loads((active_model_folder()/'model.json').read_text())
    severity = severity_manifest()
    plate_config=plate_manifest()
    plate_observations={}
    writer = cv2.VideoWriter(str(out/'annotated-intermediate.mp4'),cv2.VideoWriter_fourcc(*'mp4v'),fps,(w,h))
    if not writer.isOpened():
        cap.release();raise ValueError('Could not create annotated video')
    frames, history, tracks, review_frames = [], DamageHistory(), {}, []
    try:
        for index in range(total):
            ok,frame = cap.read()
            if not ok: raise ValueError('Video decoding stopped before the last frame')
            t = round(index/fps,3)
            plates=read_plates(frame)
            rows=vehicle_observations(detector,frame,tracker,index)
            vehicles=[]
            for row in rows[:12]:
                tid=row['id']
                car=inspect_vehicle(frame,row['xy'],tid,detector.names[row['cls']],round(row['score'],4),row['tracked'])
                if car is None:continue
                findings=car['findings'];evaluation=car['severity']
                repeated=history.update(tid,t,bool(findings)) if row['tracked'] else False
                car.update(repeat_evidence=repeated,
                    repeat_rule='At least two localized proposals in the last three tracked observations; heuristic')
                plate=match_plate(plates,car['box'])
                if plate:plate_observations.setdefault(tid,[]).append(dict(plate,time_s=t))
                car['plate']=dict(consensus(plate_observations.get(tid,[])),
                    observed_in_current_frame=plate is not None,box=plate['box'] if plate else None)
                vehicles.append(car)
                if not row['tracked']:continue
                track=tracks.setdefault(tid,dict(id=tid,tracked=row['tracked'],observations=0,proposal_frames=0,repeated_frames=0,
                    severity_votes=Counter(),first_s=t,last_s=t))
                track['observations']+=1;track['last_s']=t
                track['proposal_frames']+=bool(findings);track['repeated_frames']+=repeated
                if repeated and evaluation['label']!='unknown':track['severity_votes'][evaluation['label']]+=1
            omitted=max(0,len(rows)-12)
            annotated = paint(frame,vehicles)
            writer.write(annotated)
            if index==0:
                cv2.imwrite(str(out/'poster.jpg'),frame)
                cv2.imwrite(str(out/'annotated.jpg'),annotated)
            frames.append(dict(t=t,vehicles=vehicles,omitted_vehicles=omitted))
            if index%5==0:
                path=out/f'review-{index:04d}.jpg'
                if not cv2.imwrite(str(path),frame):raise OSError('Could not save review frame')
                review_frames.append((path,frames[-1]))
            if index%2==0: status(state='processing',progress=(index+1)/total,
                message=f'YOLO11 + damage + severity · {index+1}/{total} sampled frames')
    finally:
        cap.release();writer.release()
    release_runtime()
    with (out/'encode-annotated.log').open('w') as log:
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-i',str(out/'annotated-intermediate.mp4'),
            '-an','-c:v','libx264','-crf','20','-preset','fast','-movflags','+faststart',*ffmpeg_threads(),str(out/'annotated.mp4')],
            stdout=subprocess.DEVNULL,stderr=log,check=True,timeout=120)
    (out/'annotated-intermediate.mp4').unlink()
    # Predictions remain predictions; exporting does not create human evidence.
    from src.damage_data import labeling_config, make_tasks
    config=labeling_config(localizer_manifest['classes']).replace('</View>',
        '<RectangleLabels name="vehicle_severity" toName="image"><Label value="Light"/>'
        '<Label value="Medium"/><Label value="Severe"/><Label value="Unknown"/></RectangleLabels></View>')
    tasks=[]
    for path,entry in review_frames:
        task=make_tasks([path],localizer_manifest['classes'],root=ROOT/'artifacts')[0]
        results=[]
        for car in entry['vehicles']:
            regions=[('damage',f['label'],f['box'],f['confidence']) for f in car['findings']]
            if car['findings']:
                regions.append(('vehicle_severity',car['severity']['label'].title(),car['box'],car['severity']['confidence']))
            for control,label,xy,score in regions:
                x,y,r,b=xy
                region=dict(id=f'pred-{len(results)}',from_name=control,to_name='image',type='rectanglelabels',
                    original_width=w,original_height=h,image_rotation=0,
                    value=dict(x=x*100,y=y*100,width=(r-x)*100,height=(b-y)*100,rotation=0,rectanglelabels=[label]))
                if score is not None:region['score']=score
                results.append(region)
        task['data']['video_time_s']=entry['t']
        task['predictions']=[dict(model_version=localizer_manifest['sha256']+'+'+(severity['sha256'] if severity else 'no-severity'),result=results)]
        tasks.append(task)
    write_json(out/'labelstudio.json',tasks)
    (out/'label_config.xml').write_text(config)
    counts=Counter()
    for track in tracks.values():
        votes=track.pop('severity_votes')
        label=aggregate_severity(votes)
        track.update(severity=label,severity_votes=dict(votes),
                     severity_aggregation='At least two accepted observations and 60% agreement; otherwise unknown',
                     candidate_damage=track['repeated_frames']>0)
        track['plate']=consensus(plate_observations.get(track['id'],[]))
        counts[label] += 1
    result=dict(kind='vehicle_damage_video',version=3,media_kind='video',source=source,width=w,height=h,duration_s=total/fps,
        processed_fps=fps,frames=frames,tracks=list(tracks.values()),diagnostics=inspection_diagnostics(frames),
        summary=dict(unique_tracks=len(tracks),subject_records=len(tracks),untracked_observations=sum(c.get('tracked') is False for f in frames for c in f['vehicles']),candidate_damage_tracks=sum(t['candidate_damage'] for t in tracks.values()),
            severity_counts=dict(counts),elapsed_s=round(time.monotonic()-started,2),
            frames=len(frames),frames_with_proposals=sum(any(c['findings'] for c in f['vehicles']) for f in frames)),
        manifest=dict(video_sha256=sha(video),vehicle_model_sha256=sha(ROOT/'models/yolo11n.pt'),
            plate_model=plate_config,plate_model_sha256=sha(ROOT/'models/alpr/model.json') if plate_config else None,
            localizer_sha256=localizer_manifest['sha256'],severity_sha256=severity['sha256'] if severity else None,
            localizer_version=localizer_manifest.get('version'),severity_version=severity.get('version') if severity else None,
            source_hashes={p:sha(ROOT/p) for p in ('src/damage_video.py','src/damage_detection.py','src/damage_severity.py','src/number_plates.py')},
            tracker='ByteTrack with untracked detections retained',track_buffer_seconds=3,processing_width_limit=1920,inference_device='cpu',inference_backend=runtime_info(),
            exported_vehicle_model=getattr(detector,'record',None),accuracy_validated_on_video=False,
            localizer_test=localizer_manifest.get('operating_point_evaluation'),
            severity_test=severity.get('held_out_evaluation') if severity else None),
        limitations=['Low-quality damage localizer: false positives and missed defects remain',
            'Severity classifier trained on close-up photographs, not validated road video',
            'No finding is not evidence of an undamaged car; unknown does not mean light',
            'Two-of-three repeated proposals are a heuristic, not independent verification',
            'Model scores are not calibrated probabilities or percent physical damage',
            'Cars, buses, trucks and motorcycles are detected; damage/severity covers passenger cars only',
            'Untracked detections have observation IDs, are not unique vehicles and cannot vote for temporal severity',
            'Largest 12 tracked vehicles per sampled frame are evaluated; others counted as omitted',
            'Tracking at a reduced frame rate may split or merge IDs; counts are track counts',
            'No impact on traffic lights or mechanical/insurance/safety decisions'],
        affects_signal_control=False,reviewed_by_human=False,labelstudio_review_frames=len(tasks))
    write_json(out/'damage-video.json',result)
    status(state='complete',progress=1,message='Video damage analysis complete; review candidate boxes')
    return result


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--seconds',type=float,default=15)
    a=p.parse_args();video,source=source_video(a.source)
    result=process_damage_video(video,a.out,source,a.seconds)
    print(json.dumps(result['summary']))
