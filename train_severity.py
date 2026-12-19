"""Train and evaluate a real three-class visual severity model on image pixels."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil
import numpy as np
from src.vision import ROOT, write_json


def classification_metrics(rows, classes, threshold=0., margin=0.):
    matrix = np.zeros((len(classes), len(classes)), dtype=int)
    accepted = correct = 0
    for row in rows:
        scores = row['scores']; label = max(scores, key=scores.get)
        values = sorted(scores.values(), reverse=True)
        if values[0] < threshold or values[0] - values[1] < margin:
            continue
        accepted += 1; correct += label == row['truth']
        matrix[classes.index(row['truth']), classes.index(label)] += 1
    per = {}
    for i, name in enumerate(classes):
        tp = int(matrix[i, i]); fp = int(matrix[:, i].sum()) - tp; fn = int(matrix[i, :].sum()) - tp
        precision = tp / max(1, tp + fp); recall = tp / max(1, tp + fn)
        per[name] = dict(precision=precision, recall=recall, f1=2*precision*recall/max(1e-12, precision+recall),
                         support=int(matrix[i, :].sum()))
    return dict(images=len(rows), accepted=accepted, coverage=accepted/max(1, len(rows)),
                accuracy=correct/max(1, accepted), macro_f1=float(np.mean([r['f1'] for r in per.values()])),
                confusion_matrix=matrix.tolist(), matrix_order=classes, per_class=per,
                note='Recall and macro-F1 here are conditional on accepted images; coverage is reported separately')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--device', default='mps')
    p.add_argument('--epochs', type=int, default=20)
    p.add_argument('--batch', type=int, default=32)
    a = p.parse_args()
    if a.out.exists():
        p.error('Use a fresh experiment directory')
    provenance = json.loads((a.data/'provenance.json').read_text())
    groups = {}
    for image in provenance['images']:
        if image['split'] == 'quarantine': continue
        key = image['near_duplicate_group']
        if key in groups and groups[key] != image['split']:
            raise ValueError('Image group leaks between splits')
        groups[key] = image['split']
    import torch
    torch.set_num_threads(4)
    if a.device == 'mps' and not torch.backends.mps.is_available():
        raise ValueError('Apple GPU is not available in this process')
    from ultralytics import YOLO
    a.out.mkdir(parents=True)
    shutil.copyfile(__file__, a.out/'training-script.py')
    initialization = ROOT/'models/yolo11n-cls.pt'
    model = YOLO(str(initialization))
    model.train(data=str(a.data.resolve()), epochs=a.epochs, imgsz=224,
        batch=a.batch, device=a.device, workers=0, project=str(a.out.parent.resolve()), name=a.out.name,
        exist_ok=True, seed=42, deterministic=True, plots=False, cache=False,
        optimizer='AdamW', lr0=.001, cos_lr=True, amp=False, patience=a.epochs,
        scale=.15, fliplr=.5, auto_augment='randaugment', erasing=.1)
    weights = a.out/'weights/best.pt'
    model = YOLO(str(weights)); classes = list(model.names.values())
    if set(classes) != {'light', 'medium', 'severe'}:
        raise ValueError('Unexpected classifier classes')
    results = {}
    for split in ('val', 'test'):
        paths = sorted((a.data/split).glob('*/*.jpg'))
        rows = []
        for start in range(0, len(paths), a.batch):
            batch = paths[start:start+a.batch]
            predictions = model.predict([str(p) for p in batch], device=a.device, imgsz=224,
                                        batch=a.batch, verbose=False)
            for path, pred in zip(batch, predictions):
                rows.append(dict(image=path.name, truth=path.parent.name,
                    scores={model.names[i]:float(v) for i,v in enumerate(pred.probs.data.cpu().tolist())}))
        results[split] = rows
        write_json(a.out/(split+'-predictions.json'), rows)
    # A simple predeclared selective rule, chosen on validation only.
    candidates = []
    for threshold in (.5, .6, .7, .8, .9):
        m = classification_metrics(results['val'], classes, threshold, .15)
        candidates.append(dict(threshold=threshold, metrics=m))
    eligible = [c for c in candidates if c['metrics']['accuracy'] >= .7 and c['metrics']['coverage'] >= .25]
    selected = max(eligible, key=lambda c:c['metrics']['coverage']) if eligible else max(candidates, key=lambda c:c['metrics']['accuracy']*c['metrics']['coverage'])
    threshold = selected['threshold']
    report = dict(validation_candidates=candidates, confidence_threshold=threshold, margin=.15,
        threshold_selected_on='validation only; target accepted accuracy >= .70 with coverage >= .25',
        test=classification_metrics(results['test'], classes),
        selective_test=classification_metrics(results['test'], classes, threshold, .15))
    write_json(a.out/'evaluation.json', report)
    metadata = dict(task='visual_damage_severity', version='severity-v1', architecture='YOLO11n-cls',
        sha256=hashlib.sha256(weights.read_bytes()).hexdigest(), classes=classes,
        confidence_threshold=threshold, minimum_margin=.15, imgsz=224, device=a.device, epochs=a.epochs,
        held_out_evaluation=report, dataset_counts=provenance['counts'],
        dataset_manifest_sha256=hashlib.sha256((a.data/'provenance.json').read_bytes()).hexdigest(),
        provenance={k:v for k,v in provenance.items() if k!='images'},
        packages={n:importlib.metadata.version(n) for n in ('ultralytics','torch','numpy')},
        limitations=provenance['limitations'] + ['Uncalibrated model scores',
            'Conditional severity only after a separate localizer proposes visible damage; no healthy class'])
    write_json(a.out/'model.json', metadata)
    print(json.dumps(dict(test=report['test'], selective=report['selective_test'], threshold=threshold)), flush=True)


if __name__ == '__main__': main()
