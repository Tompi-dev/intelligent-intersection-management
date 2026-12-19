"""Train a YOLO11n crop classifier on reviewed, independently split images.

Expected data/{train,val,test}/{class}/*.jpg. Never train on unverified labels.
Models are installed only after a held-out evaluation; low-confidence outputs abstain.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
from src.vehicle_inspection import TASKS
from src.vision import ROOT,write_json


def validate_data(folder,task):
    classes=set(TASKS[task]['classes']);hashes=set();counts={}
    for split in ('train','val','test'):
        base=folder/split
        if not base.is_dir() or {p.name for p in base.iterdir() if p.is_dir()}!=classes:
            raise ValueError(f'{split} must have exactly {sorted(classes)} folders')
        counts[split]={}
        for label in sorted(classes):
            images=[p for p in (base/label).rglob('*') if p.suffix.lower() in {'.jpg','.jpeg','.png','.webp'}]
            if len(images)<5:raise ValueError(f'At least five reviewed images per class/split required: {split}/{label}; this is only a smoke minimum, not an adequate dataset')
            counts[split][label]=len(images)
            for p in images:
                digest=hashlib.sha256(p.read_bytes()).hexdigest()
                if digest in hashes:raise ValueError('Duplicate image detected; remove leakage/duplicates across splits')
                hashes.add(digest)
    manifest=folder/'provenance.json'
    if not manifest.is_file():raise ValueError('Provide provenance.json with source, license and group_split_policy (vehicle/camera identity)')
    provenance=json.loads(manifest.read_text())
    if any(not isinstance(provenance.get(k),str) or not provenance[k].strip() for k in ('source','license','group_split_policy')):raise ValueError('Incomplete data provenance')
    return dict(counts=counts,provenance=provenance)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--task',choices=TASKS,required=True);p.add_argument('--data',type=Path,required=True);p.add_argument('--epochs',type=int,default=30);p.add_argument('--device',default='cpu');p.add_argument('--out',type=Path,required=True);p.add_argument('--install',action='store_true')
    a=p.parse_args();data=validate_data(a.data,a.task)
    if a.out.exists():p.error('Use a new output folder')
    if not 1<=a.epochs<=500:p.error('epochs must be 1..500')
    from ultralytics import YOLO
    model=YOLO('yolo11n-cls.pt')
    model.train(data=str(a.data.resolve()),epochs=a.epochs,imgsz=224,batch=8,device=a.device,workers=0,project=str(a.out.parent.resolve()),name=a.out.name,exist_ok=False,seed=42,cache=False)
    weights=a.out/'weights/best.pt';trained=YOLO(str(weights))
    evaluation=trained.val(data=str(a.data.resolve()),split='test',device=a.device,workers=0)
    metrics=dict(top1=float(evaluation.top1),top5=float(evaluation.top5))
    metadata=dict(task=a.task,classes=TASKS[a.task]['classes'],sha256=hashlib.sha256(weights.read_bytes()).hexdigest(),held_out_evaluation=metrics,data=data,confidence_threshold=.85,limitations='Model confidence is not calibrated probability; same-vehicle/camera leakage requires manual dataset review')
    write_json(a.out/'model.json',metadata)
    if a.install:
        folder=ROOT/'models/inspection'/a.task
        if folder.exists():p.error('Installed model exists; preserve it and version manually')
        folder.mkdir(parents=True);shutil.copyfile(weights,folder/'best.pt');write_json(folder/'model.json',metadata)
    print(json.dumps(metadata,indent=2))

if __name__=='__main__':main()
