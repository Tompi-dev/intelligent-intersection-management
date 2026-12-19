"""Versioned YOLO11 damage training with separate validation/test evidence."""
import argparse
from collections import Counter
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import shutil
from src.damage_data import read_boxes
from src.vision import ROOT, write_json


def validate_dataset(folder):
    folder = Path(folder)
    names = json.loads((folder/'classes.json').read_text())
    provenance = json.loads((folder/'provenance.json').read_text())
    if not isinstance(names, list) or not names or len(set(names)) != len(names):
        raise ValueError('Invalid damage classes')
    if not provenance.get('license') or not provenance.get('original_source'):
        raise ValueError('Dataset provenance is required')
    seen = set()
    counts = {}
    for split in ('train', 'val', 'test'):
        images = list((folder/'images'/split).glob('*.jpg'))
        if not images:
            raise ValueError('Missing '+split+' images')
        counts[split] = len(images)
        for image in images:
            digest = hashlib.sha256(image.read_bytes()).hexdigest()
            if digest in seen:
                raise ValueError('Exact duplicate in dataset')
            seen.add(digest)
            read_boxes(folder/'labels'/split/(image.stem+'.txt'), names)
    groups = {}
    for item in provenance.get('images', []):
        split = item['split']
        if split not in counts:
            continue
        key = item['near_duplicate_group']
        if key in groups and groups[key] != split:
            raise ValueError('Near-duplicate group leakage across splits')
        groups[key] = split
    return names, provenance, counts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--epochs', type=int, default=40)
    p.add_argument('--imgsz', type=int, default=640)
    p.add_argument('--device', default='cpu')
    p.add_argument('--batch', type=int, default=8)
    p.add_argument('--freeze', type=int, default=0)
    p.add_argument('--resume', action='store_true', help='Resume this experiment from its last saved optimizer checkpoint')
    p.add_argument('--skip-test', action='store_true', help='Evaluate test later with evaluate_damage.py')
    p.add_argument('--install', action='store_true', help='Legacy first installation only; never replaces an existing model')
    a = p.parse_args()
    names, provenance, counts = validate_dataset(a.data)
    if a.out.exists() and not a.resume:
        p.error('Choose a fresh experiment directory')
    checkpoint=a.out/'weights/last.pt'
    if a.resume and not checkpoint.is_file():p.error('No saved last.pt checkpoint to resume')
    if a.resume and (a.out/'model.json').is_file():p.error('Completed experiments are immutable; choose a new one')
    if a.install and (ROOT/'models/damage').exists():
        p.error('Preserve the active model; use install_damage.py for a versioned installation')
    if not 1 <= a.epochs <= 300 or not 224 <= a.imgsz <= 1280 or a.imgsz % 32:
        p.error('Invalid epochs/image size')
    if not 1 <= a.batch <= 32 or not 0 <= a.freeze <= 23:
        p.error('Invalid batch/freeze')
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(a.out.parent).free < 1024**3:
        p.error('Free at least 1 GB before training')
    import torch
    torch.set_num_threads(4)
    if a.device == 'auto':
        a.device = 'mps' if torch.backends.mps.is_available() else 'cpu'
    if a.device == 'mps' and not torch.backends.mps.is_available():
        p.error('MPS is not available in this process')
    from ultralytics import YOLO
    initialization = ROOT/'models/yolo11n.pt'
    settings = dict(data=str((a.data/'data.yaml').resolve()), epochs=a.epochs, imgsz=a.imgsz,
        batch=a.batch, device=a.device, workers=0, project=str(a.out.parent.resolve()),
        name=a.out.name, exist_ok=False, seed=42, deterministic=True, cache=False,
        plots=False, optimizer='AdamW', lr0=.001, freeze=a.freeze,
        close_mosaic=min(5, a.epochs), cos_lr=True, save=True, amp=False)
    a.out.mkdir(parents=True,exist_ok=a.resume)
    snapshot=a.out/'source'
    snapshot.mkdir(exist_ok=True)
    snapshot_name='train_damage-resume.py' if a.resume else 'train_damage.py'
    shutil.copyfile(Path(__file__),snapshot/snapshot_name)
    resume_sha256=hashlib.sha256(checkpoint.read_bytes()).hexdigest() if a.resume else None
    if a.resume:
        model=YOLO(str(checkpoint))
        model.train(resume=True,device=a.device,workers=0)
    else:
        # Trainer creates the experiment directory; source snapshot may already exist.
        settings['exist_ok']=True
        model=YOLO(str(initialization))
        model.train(**settings)
    weights = a.out/'weights/best.pt'
    trained = YOLO(str(weights))
    metrics = None
    if not a.skip_test:
        result = trained.val(data=str((a.data/'data.yaml').resolve()), split='test', device=a.device,
            imgsz=a.imgsz, batch=a.batch, workers=0, plots=False,
            project=str(a.out.resolve()), name='held-out-test')
        metrics = dict(map50=float(result.box.map50), map50_95=float(result.box.map),
            precision=float(result.box.mp), recall=float(result.box.mr), test_images=counts['test'])
    support = {}
    for split in counts:
        support[split] = dict(Counter(names[box[0]] for label in (a.data/'labels'/split).glob('*.txt')
            for box in read_boxes(label, names)))
    metadata = dict(task='damage_detection', architecture='YOLO11n detect, COCO initialized transfer learning',
        classes=names, sha256=hashlib.sha256(weights.read_bytes()).hexdigest(),
        initialization_sha256=hashlib.sha256(initialization.read_bytes()).hexdigest(),
        held_out_evaluation=metrics,
        provenance={k:v for k,v in provenance.items() if k!='images'}, dataset_counts=counts,
        class_support=support, dataset_path=str(a.data.resolve()),
        dataset_manifest_sha256=hashlib.sha256((a.data/'provenance.json').read_bytes()).hexdigest(),
        confidence_threshold=.5, pilot=provenance.get('pilot', True), epochs=a.epochs,
        device=a.device, imgsz=a.imgsz, training_settings=settings,
        resumed_from_sha256=resume_sha256,
        packages={n:importlib.metadata.version(n) for n in ('ultralytics','torch','numpy')}, python=platform.python_version(),
        limitations=['Polygons converted to enclosing boxes', 'No inferred safety/severity or repair cost',
            'No findings do not prove absence of damage', 'No dedicated intact-vehicle negative cohort',
            'Image grouping is not verified vehicle/camera identity separation'])
    write_json(a.out/'model.json', metadata)
    if a.install:
        folder = ROOT/'models/damage'
        folder.mkdir(parents=True)
        shutil.copyfile(weights, folder/'best.pt')
        write_json(folder/'model.json', metadata)
    print(json.dumps(metadata, indent=2), flush=True)


if __name__ == '__main__':
    main()
