"""Transparent detection matching and validation-only operating-point selection."""
from collections import Counter
from pathlib import Path
from src.damage_data import read_boxes
from src.damage_detection import image_quality

THRESHOLDS = (.05, .10, .15, .20, .25, .30, .40, .50, .60, .70, .80)


def iou(a, b):
    x, y = max(a[0], b[0]), max(a[1], b[1])
    r, bottom = min(a[2], b[2]), min(a[3], b[3])
    intersection = max(0, r-x)*max(0, bottom-y)
    total = (a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-intersection
    return intersection/total if total > 0 else 0


def match(predictions, truth, threshold, overlap=.5):
    """Greedy confidence-first, class-aware, one-to-one matches at IoU>=0.5."""
    used = set()
    counts = Counter()
    per_class = {}
    for p in sorted((p for p in predictions if p['confidence'] >= threshold), key=lambda p:p['confidence'], reverse=True):
        cls = p['class_id']
        candidates = [(iou(p['box'], g['box']), i) for i, g in enumerate(truth) if i not in used and g['class_id'] == cls]
        value, index = max(candidates, default=(0, -1))
        kind = 'tp' if value >= overlap and index >= 0 else 'fp'
        if kind == 'tp':used.add(index)
        counts[kind] += 1
        per_class.setdefault(cls, Counter())[kind] += 1
    for i, g in enumerate(truth):
        if i not in used:
            counts['fn'] += 1
            per_class.setdefault(g['class_id'], Counter())['fn'] += 1
    return counts, per_class


def rates(counts):
    tp, fp, fn = (int(counts.get(k, 0)) for k in ('tp', 'fp', 'fn'))
    precision = tp/(tp+fp) if tp+fp else 0
    recall = tp/(tp+fn) if tp+fn else 0
    return dict(tp=tp, fp=fp, fn=fn, precision=precision, recall=recall,
        f1=2*precision*recall/(precision+recall) if precision+recall else 0)


def summarize(rows, threshold, quality_gate=True, minimum_side=24):
    all_counts, accepted_counts = Counter(), Counter()
    classes = {}
    accepted = 0
    for row in rows:
        allow = not quality_gate or row['quality']['assessable']
        accepted += int(allow)
        predictions = [p for p in row['predictions'] if min((p['box'][2]-p['box'][0])*row['width'],
            (p['box'][3]-p['box'][1])*row['height']) >= minimum_side] if allow else []
        counts, per_class = match(predictions, row['truth'], threshold)
        all_counts.update(counts)
        if allow:accepted_counts.update(counts)
        for cls, values in per_class.items():classes.setdefault(cls, Counter()).update(values)
    return dict(**rates(all_counts), images=len(rows), accepted_images=accepted,
        coverage=accepted/len(rows) if rows else 0, accepted_image_metrics=rates(accepted_counts),
        per_class={str(k):rates(v) for k,v in sorted(classes.items())}, threshold=threshold,
        quality_gate=quality_gate, minimum_box_side_px=minimum_side,
        semantics='All-image recall counts missed boxes on abstained images; abstention never means undamaged')


def select_threshold(validation_rows):
    table = [summarize(validation_rows, threshold) for threshold in THRESHOLDS]
    best = max(table, key=lambda s:(s['f1'], s['threshold']))
    return dict(threshold=best['threshold'], rule='Maximize micro-F1 on validation; ties choose higher threshold',
        selected_metrics=best, candidates=table)


def collect_predictions(model, folder, names, split, device='cpu', corruption='clear', imgsz=640):
    import cv2
    import numpy as np
    rows = []
    paths = sorted((Path(folder)/'images'/split).glob('*.jpg'))
    for index, path in enumerate(paths, 1):
        image = cv2.imread(str(path))
        if image is None:raise ValueError('Cannot read '+str(path))
        if corruption == 'blur':image = cv2.GaussianBlur(image, (0,0), 3)
        elif corruption == 'dark':image = np.rint(image.astype(float)*.25).astype(np.uint8)
        elif corruption != 'clear':raise ValueError('Unknown corruption')
        h,w = image.shape[:2]
        prediction = model.predict(image, device=device, imgsz=imgsz, conf=.05, iou=.7, verbose=False)[0]
        boxes = prediction.boxes
        predicted = [dict(class_id=int(cls), confidence=float(conf), box=[x/w,y/h,r/w,b/h])
            for (x,y,r,b),conf,cls in zip(boxes.xyxy.cpu().tolist(), boxes.conf.cpu().tolist(), boxes.cls.cpu().tolist())]
        truth = [dict(class_id=cls, box=[x-bw/2,y-bh/2,x+bw/2,y+bh/2])
            for cls,x,y,bw,bh in read_boxes(Path(folder)/'labels'/split/(path.stem+'.txt'),names)]
        rows.append(dict(image=path.name,width=w,height=h,quality=image_quality(image),predictions=predicted,truth=truth))
        if index%40 == 0:print(f'{split}/{corruption}: {index}/{len(paths)} images',flush=True)
    return rows
