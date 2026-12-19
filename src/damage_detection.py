"""Specialist damage localization. COCO vehicle weights do not detect damage."""
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
import time
from functools import lru_cache
from src.vision import ROOT, write_json


@lru_cache(maxsize=3)
def damage_model(weights, sha256):
    """Reuse an immutable detector during video inference, keyed by its hash."""
    if hashlib.sha256(Path(weights).read_bytes()).hexdigest() != sha256:
        raise ValueError('Damage weights changed after activation')
    from src.inference_backend import yolo_class
    YOLO=yolo_class()
    return YOLO(str(weights))


def active_model_folder(root=None):
    folder=Path(root or ROOT/'models/damage')
    pointer=folder/'active.json'
    if not pointer.is_file():return folder
    data=json.loads(pointer.read_text())
    version=data.get('version','')
    if not isinstance(version,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',version):
        raise ValueError('Invalid damage model version pointer')
    selected=folder/'versions'/version
    if not selected.resolve().is_relative_to((folder/'versions').resolve()):
        raise ValueError('Invalid damage model version path')
    return selected


def image_quality(image):
    import cv2
    h,w=image.shape[:2]
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
    blur=float(cv2.Laplacian(gray,cv2.CV_64F).var())
    mean=float(gray.mean())
    reason='Image passes heuristic quality gates'
    if min(h,w)<256:reason='Image is smaller than 256 pixels on its shorter side'
    elif blur<20:reason='Image is too blurred for surface details'
    elif mean<15:reason='Image is too dark for surface details'
    return dict(width=w,height=h,blur_score=round(blur,2),mean_luma=round(mean,2),
        assessable=min(h,w)>=256 and blur>=20 and mean>=15,reason=reason)


def assess_damage(image,model_dir=None):
    import cv2
    folder=Path(model_dir) if model_dir else active_model_folder()
    base=dict(findings=[],status='unknown',warning='No finding is not proof of an undamaged vehicle. Human review required.',affects_signal_control=False)
    metadata=folder/'model.json';weights=folder/'best.pt'
    if not metadata.is_file() or not weights.is_file():return dict(base,reason='Specialist damage model is not installed')
    data=json.loads(metadata.read_text())
    if data.get('task')!='damage_detection' or hashlib.sha256(weights.read_bytes()).hexdigest()!=data.get('sha256'):
        return dict(base,reason='Damage model task or checksum mismatch')
    base.update(model_sha256=data['sha256'],model_version=data.get('version','pilot-v1'))
    h,w=image.shape[:2];quality=image_quality(image)
    if not quality['assessable']:return dict(base,reason=quality['reason'],quality=quality)
    model=damage_model(str(weights), data['sha256'])
    if model.task!='detect' or set(model.names.values())!=set(data['classes']):return dict(base,reason='Damage detector output schema does not match model manifest')
    prediction=model.predict(image,device='cpu',imgsz=640,conf=data.get('confidence_threshold',.5),verbose=False)[0]
    findings=[]
    for box,score,cls in zip(prediction.boxes.xyxy.cpu().tolist(),prediction.boxes.conf.cpu().tolist(),prediction.boxes.cls.cpu().tolist()):
        x,y,r,b=box
        if min(r-x,b-y)<24:continue
        findings.append(dict(label=model.names[int(cls)],confidence=round(float(score),4),box=[x/w,y/h,r/w,b/h]))
    return dict(base,status='candidate_damage_detected' if findings else 'no_findings',findings=findings,
        reason='Specialist model estimates on visible surfaces; not a crash or roadworthiness verdict',quality=quality,
        confidence_threshold=data.get('confidence_threshold',.5),minimum_box_side_px=24,
        held_out_evaluation=data.get('held_out_evaluation'),source=data.get('provenance'))


def decode_photo(raw):
    """Bound decoding before allocating a large image; apply EXIF orientation once."""
    import cv2
    import numpy as np
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format not in {'JPEG', 'PNG', 'WEBP'}:
                raise ValueError('Use a JPEG, PNG or WebP photo')
            if image.width * image.height > 24_000_000:
                raise ValueError('Choose a photo smaller than 24 megapixels')
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.thumbnail((1600, 1600))
            return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise ValueError('Cannot decode this photo') from exc


def read_video_frame(video, time_s):
    import cv2
    if isinstance(time_s, bool) or not isinstance(time_s, (int, float)) or not math.isfinite(time_s) or time_s < 0:
        raise ValueError('Invalid video frame time')
    from src.inference_backend import video_capture
    cap = video_capture(video)
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, time_s * 1000)
        ok, frame = cap.read()
        if not ok or frame is None:
            raise ValueError('Cannot decode this video frame')
        return frame
    finally:
        cap.release()


def save_assessment(frame, out, source):
    """Retain the exact image, model outputs, timing and reviewable predictions."""
    import cv2
    from src.damage_data import labeling_config, make_tasks
    if frame is None or not frame.size:
        raise ValueError('An image is required')
    out = Path(out)
    started = time.perf_counter()
    model_folder=active_model_folder()
    result = assess_damage(frame,model_folder)
    from src.damage_severity import assess_severity
    result['severity'] = assess_severity(frame,result['findings'])
    result['elapsed_s'] = round(time.perf_counter() - started, 3)
    result['input'] = source
    result['reviewed_by_human'] = False
    result['model_scope'] = 'Image-grouped close-up damage research; no validated CCTV or new-vehicle generalization'
    out.mkdir(parents=True, exist_ok=False)
    image_path = out / 'frame.jpg'
    if not cv2.imwrite(str(image_path), frame):
        raise OSError('Cannot save inspection image')
    result['image_sha256'] = hashlib.sha256(image_path.read_bytes()).hexdigest()
    annotated = frame.copy()
    h, w = frame.shape[:2]
    for finding in result['findings']:
        x, y, r, b = [int(n * (w if i % 2 == 0 else h)) for i, n in enumerate(finding['box'])]
        cv2.rectangle(annotated, (x, y), (r, b), (93, 165, 242), 2)
        text = f"{finding['label']} {finding['confidence']:.2f}"
        cv2.putText(annotated, text, (x, max(18, y - 5)), cv2.FONT_HERSHEY_SIMPLEX, .55, (50, 40, 40), 3)
        cv2.putText(annotated, text, (x, max(18, y - 5)), cv2.FONT_HERSHEY_SIMPLEX, .55, (93, 165, 242), 1)
    if not cv2.imwrite(str(out / 'annotated.jpg'), annotated):
        raise OSError('Cannot save annotated image')
    manifest = model_folder/'model.json'
    if manifest.is_file():
        data = json.loads(manifest.read_text())
        names = data['classes']
        tasks = make_tasks([image_path], names, root=ROOT / 'artifacts')
        boxes = []
        for i, finding in enumerate(result['findings']):
            x, y, r, b = finding['box']
            boxes.append(dict(id=f'damage-{i}', from_name='damage', to_name='image', type='rectanglelabels',
                original_width=w, original_height=h, image_rotation=0, score=finding['confidence'],
                value=dict(x=x*100, y=y*100, width=(r-x)*100, height=(b-y)*100, rotation=0, rectanglelabels=[finding['label']])))
        tasks[0]['predictions'] = [dict(model_version=data['sha256'], result=boxes)]
        write_json(out / 'labelstudio.json', tasks)
        (out / 'label_config.xml').write_text(labeling_config(names))
        result['labelstudio_predictions'] = True
    write_json(out / 'damage.json', result)
    return result
