"""Pin official ONNX plate detector/OCR assets for offline inference."""
import hashlib
import importlib.metadata
import json
from pathlib import Path
import urllib.request
from src.vision import ROOT,write_json


def download(url,path,limit=100*1024**2):
    path=Path(path);tmp=path.with_suffix(path.suffix+'.download')
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'IntersectionLabResearch/1.0'}),timeout=90) as response,tmp.open('wb') as f:
        total=0
        while chunk:=response.read(1024**2):
            total+=len(chunk)
            if total>limit:raise ValueError('Unexpected model asset size')
            f.write(chunk)
    tmp.replace(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    folder=ROOT/'models/alpr'
    if (folder/'model.json').is_file():raise ValueError('Preserve installed ANPR weights; use a new version for changes')
    folder.mkdir(parents=True,exist_ok=True)
    import onnxruntime as ort
    ort.disable_telemetry_events()
    from open_image_models.detection.core.hub import DETECTION_MODELS
    from fast_plate_ocr.inference.hub import AVAILABLE_ONNX_MODELS
    detector_name='yolo-v9-t-384-license-plate-end2end';ocr_name='cct-xs-v2-global-model'
    detector_url=DETECTION_MODELS[detector_name].url
    ocr_url,config_url=AVAILABLE_ONNX_MODELS[ocr_name]
    files={}
    for name,url in [('detector.onnx',detector_url),('ocr.onnx',ocr_url),('ocr.yaml',config_url)]:
        checksum=download(url,folder/name);files[name]=dict(url=url,sha256=checksum,bytes=(folder/name).stat().st_size)
        print(name,files[name]['bytes'],checksum,flush=True)
    write_json(folder/'model.json',dict(task='automatic_number_plate_recognition',version='anpr-v1',
        detector=detector_name,ocr=ocr_name,files=files,provider='CPUExecutionProvider',
        detector_threshold=.5,ocr_threshold=.9,minimum_plate_width=60,minimum_plate_height=18,
        consensus_minimum_observations=2,consensus_share=.6,
        source='https://github.com/ankandrew/fast-alpr',
        packages={n:importlib.metadata.version(n) for n in ('fast-alpr','fast-plate-ocr','open-image-models','onnxruntime')},
        limitations=['Global pretrained OCR, not independently validated on Kazakhstan plates',
            'No registration database or owner identification',
            'Unreadable or unseen plates stay unknown',
            'Automatic text is a proposal requiring human confirmation',
            'Repeated video frames are not independent validation']))
    notices=ROOT/'third_party';notices.mkdir(exist_ok=True)
    for repo,branch in [('fast-alpr','master'),('fast-plate-ocr','master'),('open-image-models','main')]:
        download(f'https://raw.githubusercontent.com/ankandrew/{repo}/{branch}/LICENSE',notices/(repo+'-LICENSE.txt'),100_000)


if __name__=='__main__':main()
