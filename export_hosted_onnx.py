"""Export the existing pinned YOLO weights for a Torch-free CPU deployment."""
import json
from pathlib import Path
import shutil
from src.vision import ROOT, sha, write_json

MODELS={
    'vehicle':('models/yolo11n.pt',640),
    'aerial':('models/yolo11n-obb.pt',640),
    'damage':('models/damage/versions/full-v2/best.pt',640),
    'severity':('models/damage-severity/best.pt',224),
}

def main():
    from ultralytics import YOLO
    folder=ROOT/'models/onnx-v1';folder.mkdir(exist_ok=True)
    records={}
    for key,(relative,size) in MODELS.items():
        source=ROOT/relative;target=folder/(key+'.onnx')
        metadata=folder/(key+'.json')
        if target.exists() and metadata.exists():
            record=json.loads(metadata.read_text())
            if record['source_sha256']==sha(source) and record['sha256']==sha(target):
                records[relative]=record;continue
            raise ValueError('Existing export changed; use a new version directory')
        model=YOLO(str(source))
        generated=Path(model.export(format='onnx',imgsz=size,opset=17,simplify=False,
            device='cpu',dynamic=False,batch=1,half=False,nms=False))
        shutil.move(str(generated),target)
        record=dict(source=relative,source_sha256=sha(source),file=target.relative_to(ROOT).as_posix(),
            sha256=sha(target),task=model.task,names=model.names,imgsz=size,opset=17,
            precision='FP32',quantized=False,exporter='Ultralytics',license='AGPL-3.0 / Enterprise')
        write_json(metadata,record);records[relative]=record
        print(key,record['sha256'],flush=True)
    write_json(folder/'manifest.json',dict(version='onnx-v1',models=records,
        note='Exports of existing weights, no retraining. Evaluation of the original models is not a separate ONNX validation.'))

if __name__=='__main__':main()
