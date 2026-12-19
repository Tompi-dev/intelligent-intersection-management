"""Local ONNX plate detection and OCR; never invents unreadable identifiers."""
from collections import Counter
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
from src.vision import ROOT


def manifest():
    path=ROOT/'models/alpr/model.json'
    return json.loads(path.read_text()) if path.is_file() else None


@lru_cache(maxsize=1)
def engine():
    config=manifest()
    if not config:raise ValueError('ANPR model is not installed; run install_anpr.py')
    folder=ROOT/'models/alpr'
    for name,item in config['files'].items():
        if Path(name).name!=name or hashlib.sha256((folder/name).read_bytes()).hexdigest()!=item['sha256']:
            raise ValueError('ANPR asset checksum mismatch')
    import onnxruntime as ort
    ort.disable_telemetry_events()
    from fast_alpr import ALPR
    from open_image_models import create_detector
    options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
    options.log_severity_level=3;options.enable_profiling=False
    from src.inference_backend import lightweight
    if lightweight():options.enable_cpu_mem_arena=False;options.enable_mem_pattern=False
    detector=create_detector(folder/'detector.onnx',backend='yolo_v9',class_labels=['License Plate'],
        conf_thresh=config['detector_threshold'],providers=['CPUExecutionProvider'],sess_options=options)
    return ALPR(detector=detector,ocr_model=None,ocr_model_path=folder/'ocr.onnx',
        ocr_config_path=folder/'ocr.yaml',ocr_device='cpu',ocr_providers=['CPUExecutionProvider'],ocr_sess_options=options)


def normalize_plate(text):
    if not isinstance(text,str):return ''
    return re.sub(r'[^A-Z0-9]','',text.upper())


def read_plates(frame):
    config=manifest()
    if not config:return []
    h,w=frame.shape[:2];found=[]
    for prediction in engine().predict(frame):
        detection=prediction.detection;box=detection.bounding_box
        x,y,r,b=[int(v) for v in (box.x1,box.y1,box.x2,box.y2)]
        x,r=max(0,x),min(w,r);y,b=max(0,y),min(h,b)
        if r-x<config['minimum_plate_width'] or b-y<config['minimum_plate_height']:continue
        ocr=prediction.ocr
        if ocr is None:continue
        scores=ocr.confidence if isinstance(ocr.confidence,list) else [float(ocr.confidence)]
        if not scores or any(not math.isfinite(v) for v in scores):continue
        confidence=sum(scores)/len(scores)
        text=normalize_plate(ocr.text)
        if not 4<=len(text)<=12 or confidence<config['ocr_threshold']:continue
        found.append(dict(text=text,raw_text=ocr.text,confidence=round(confidence,4),
            detector_confidence=round(float(detection.confidence),4),box=[x/w,y/h,r/w,b/h],
            format_hint='resembles common KZ passenger plate' if re.fullmatch(r'\d{3}[A-Z]{2,3}\d{2}',text) else 'other or undetermined',
            region_claim=ocr.region,region_verified=False,verified_by_human=False))
    return found


def match_plate(plates,vehicle):
    x,y,r,b=vehicle;eligible=[]
    for plate in plates:
        a,c,d,e=plate['box'];cx,cy=(a+d)/2,(c+e)/2
        overlap=max(0,min(r,d)-max(x,a))*max(0,min(b,e)-max(y,c))/max(1e-12,(d-a)*(e-c))
        if x<=cx<=r and y<=cy<=b and overlap>=.9:eligible.append(plate)
    return max(eligible,key=lambda p:p['confidence']*p['detector_confidence']) if eligible else None


def consensus(observations):
    if not observations:return dict(text=None,candidate_text=None,status='not_read',confidence=None,
        reason='No sufficiently readable plate was detected on this track',verified_by_human=False)
    counts=Counter(p['text'] for p in observations);best,count=counts.most_common(1)[0]
    accepted=count>=2 and count/len(observations)>=.6
    chosen=max((p for p in observations if p['text']==best),key=lambda p:p['confidence'])
    return dict(chosen,text=best if accepted else None,candidate_text=best,status='automatic_unverified' if accepted else 'ambiguous',
        supporting_observations=count,total_observations=len(observations),votes=dict(counts),
        reason='Repeated OCR proposal; human verification still required' if accepted else 'Not enough consistent OCR observations',verified_by_human=False)
