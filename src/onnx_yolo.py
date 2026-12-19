"""Torch-free FP32 inference for the project's exported YOLO11 models.

The small result adapter supports only the fields used by this application.
Tracking uses the pinned, attributed NumPy ByteTrack subset, not synthetic IDs.
"""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import cv2
import numpy as np
from src.vision import ROOT
from third_party.bytetrack.numpy_ops import bbox_ioa, batch_probiou


class Array(np.ndarray):
    def __new__(cls,value):return np.asarray(value,dtype=np.float32).view(cls)
    def cpu(self):return self
    def numpy(self):return np.asarray(self)
    def int(self):return self.astype(np.int64)


class Boxes:
    def __init__(self,geometry,scores,classes,ids=None):
        self.geometry=Array(geometry).reshape(-1,4);self.conf=Array(scores);self.cls=Array(classes)
        self.id=Array(ids) if ids is not None else None
    def __len__(self):return len(self.conf)
    def __getitem__(self,key):
        return type(self)(self.geometry[key],self.conf[key],self.cls[key],None if self.id is None else self.id[key])
    @property
    def xyxy(self):return self.geometry
    @property
    def xywh(self):
        p=self.geometry.copy();p[:,:2]=(self.geometry[:,:2]+self.geometry[:,2:])/2;p[:,2:]=self.geometry[:,2:]-self.geometry[:,:2]
        return p


class OrientedBoxes(Boxes):
    def __init__(self,geometry,scores,classes,ids=None):
        self.geometry=Array(geometry).reshape(-1,5);self.conf=Array(scores);self.cls=Array(classes)
        self.id=Array(ids) if ids is not None else None
    @property
    def xywhr(self):return self.geometry
    @property
    def xywh(self):return self.geometry[:,:4]
    @property
    def xyxyxyxy(self):
        p=self.geometry;c=np.cos(p[:,4]);s=np.sin(p[:,4])
        u=np.stack([p[:,2]*c,p[:,2]*s],axis=1)/2;v=np.stack([-p[:,3]*s,p[:,3]*c],axis=1)/2
        center=p[:,:2]
        return Array(np.stack([center+u+v,center+u-v,center-u-v,center-u+v],axis=1))
    @property
    def xyxy(self):
        corners=self.xyxyxyxy
        return Array(np.concatenate([corners.min(axis=1),corners.max(axis=1)],axis=1))


@lru_cache(maxsize=3)
def session(path,checksum):
    import onnxruntime as ort
    if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=checksum:raise ValueError('ONNX model checksum mismatch')
    ort.disable_telemetry_events();options=ort.SessionOptions()
    options.intra_op_num_threads=1;options.inter_op_num_threads=1
    options.enable_cpu_mem_arena=False;options.enable_mem_pattern=False;options.log_severity_level=3
    return ort.InferenceSession(path,sess_options=options,providers=['CPUExecutionProvider'])


def letterbox(image,size):
    h,w=image.shape[:2];ratio=min(size/h,size/w)
    nw,nh=round(w*ratio),round(h*ratio);left,top=round((size-nw)/2-.1),round((size-nh)/2-.1)
    resized=cv2.resize(image,(nw,nh),interpolation=cv2.INTER_LINEAR)
    resized=cv2.copyMakeBorder(resized,top,size-nh-top,left,size-nw-left,cv2.BORDER_CONSTANT,value=(114,114,114))
    tensor=resized[:,:,::-1].transpose(2,0,1)[None]
    return np.ascontiguousarray(tensor,dtype=np.float32)/255,ratio,left,top


def classify_input(image,size):
    from PIL import Image
    rgb=Image.fromarray(cv2.cvtColor(image,cv2.COLOR_BGR2RGB));w,h=rgb.size
    shape=(size,int(size*h/w)) if w<h else (int(size*w/h),size)
    rgb=rgb.resize(shape,Image.Resampling.BILINEAR);left=round((shape[0]-size)/2);top=round((shape[1]-size)/2)
    rgb=rgb.crop((left,top,left+size,top+size))
    return np.ascontiguousarray(np.asarray(rgb).transpose(2,0,1)[None],dtype=np.float32)/255


def nms(geometry,scores,classes,threshold,rotated=False,agnostic=False):
    order=np.argsort(-scores,kind='stable');keep=[]
    if rotated:
        # Match upstream Fast-NMS: suppress against every higher-scoring box,
        # including a higher-scoring box that is itself suppressed.
        keep=[]
        for position,index in enumerate(order):
            higher=order[:position]
            if not agnostic:higher=higher[classes[higher]==classes[index]]
            if not len(higher) or not np.any(batch_probiou(geometry[index:index+1],geometry[higher])[0]>threshold):
                keep.append(int(index))
            if len(keep)>=300:break
        return np.asarray(keep,dtype=int)
    while len(order) and len(keep)<300:
        i=int(order[0]);keep.append(i);others=order[1:]
        if not len(others):break
        overlap=(batch_probiou(geometry[i:i+1],geometry[others]) if rotated else bbox_ioa(geometry[i:i+1],geometry[others],iou=True))[0]
        suppress=overlap>threshold
        if not agnostic:suppress&=classes[others]==classes[i]
        order=others[~suppress]
    return np.asarray(keep,dtype=int)


class OnnxYOLO:
    def __init__(self,weights):
        relative=Path(weights).resolve().relative_to(ROOT.resolve()).as_posix()
        manifest=json.loads((ROOT/'models/onnx-v1/manifest.json').read_text())
        self.record=manifest['models'].get(relative)
        if not self.record:raise ValueError('This model has no pinned ONNX export')
        if hashlib.sha256(Path(weights).read_bytes()).hexdigest()!=self.record['source_sha256']:
            raise ValueError('ONNX export does not match the active source weights')
        self.task=self.record['task'];self.names={int(k):v for k,v in self.record['names'].items()}
        self.tracker=None

    def _predict(self,image,classes=None,conf=.25,iou=.7,agnostic_nms=False,**kwargs):
        record=self.record;engine=session(str(ROOT/record['file']),record['sha256']);size=record['imgsz']
        if self.task=='classify':
            output=engine.run(None,{engine.get_inputs()[0].name:classify_input(image,size)})[0][0]
            return SimpleNamespace(probs=SimpleNamespace(data=Array(output)),boxes=None,obb=None)
        tensor,ratio,left,top=letterbox(image,size)
        output=engine.run(None,{engine.get_inputs()[0].name:tensor})[0][0].T
        nc=len(self.names);scores=output[:,4:4+nc];labels=scores.argmax(1);confidence=scores.max(1)
        mask=confidence>=conf
        if classes is not None:mask&=np.isin(labels,classes)
        rows=output[mask];labels=labels[mask];confidence=confidence[mask]
        rotated=self.task=='obb'
        geometry=rows[:,:4].copy()
        if rotated:geometry=np.concatenate([geometry,rows[:,4+nc:5+nc]],axis=1)
        else:
            geometry[:,:2]=rows[:,:2]-rows[:,2:4]/2;geometry[:,2:]=rows[:,:2]+rows[:,2:4]/2
        keep=nms(geometry,confidence,labels,iou,rotated,agnostic_nms)
        geometry=geometry[keep];confidence=confidence[keep];labels=labels[keep];h,w=image.shape[:2]
        if rotated:
            geometry[:,0]=(geometry[:,0]-left)/ratio;geometry[:,1]=(geometry[:,1]-top)/ratio;geometry[:,2:4]/=ratio
            angle=geometry[:,4]%np.pi;swap=angle>=np.pi/2
            geometry[swap,2:4]=geometry[swap,2:4][:,::-1];geometry[:,4]=angle%(np.pi/2)
            return SimpleNamespace(obb=OrientedBoxes(geometry,confidence,labels),boxes=None)
        geometry[:,[0,2]]=np.clip((geometry[:,[0,2]]-left)/ratio,0,w)
        geometry[:,[1,3]]=np.clip((geometry[:,[1,3]]-top)/ratio,0,h)
        return SimpleNamespace(boxes=Boxes(geometry,confidence,labels),obb=None)

    def predict(self,image,**kwargs):
        return [self._predict(frame,**kwargs) for frame in (image if isinstance(image,list) else [image])]

    def track(self,image,**kwargs):
        from third_party.bytetrack.byte_tracker import BYTETracker
        if self.tracker is None:
            self.tracker=BYTETracker(SimpleNamespace(track_high_thresh=.25,track_low_thresh=.1,
                new_track_thresh=.25,track_buffer=30,match_thresh=.8,fuse_score=True))
        result=self._predict(image,**kwargs);boxes=result.obb if result.obb is not None else result.boxes
        tracks=self.tracker.update(boxes,img=image)
        if len(tracks):
            if result.obb is not None:result.obb=OrientedBoxes(tracks[:,:5],tracks[:,6],tracks[:,7],tracks[:,5])
            else:result.boxes=Boxes(tracks[:,:4],tracks[:,5],tracks[:,6],tracks[:,4])
        return [result]
