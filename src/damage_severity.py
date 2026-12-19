"""Conditional visual severity. Scores are not percent physical damage.

The source has no healthy class. A localization proposal is mandatory before
invoking this classifier. No proposal means unconfirmed, never healthy.
"""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from src.vision import ROOT

CLASSES = {'light', 'medium', 'severe'}


def severity_manifest(folder=None):
    folder = Path(folder or ROOT/'models/damage-severity')
    path = folder/'model.json'
    return json.loads(path.read_text()) if path.is_file() else None


@lru_cache(maxsize=2)
def load_classifier(weights, checksum):
    if hashlib.sha256(Path(weights).read_bytes()).hexdigest() != checksum:
        raise ValueError('Severity weights do not match the manifest')
    from src.inference_backend import yolo_class
    YOLO=yolo_class()
    model = YOLO(str(weights))
    if model.task != 'classify' or set(model.names.values()) != CLASSES:
        raise ValueError('Invalid severity classifier schema')
    return model


def interpret_scores(scores, threshold, margin):
    import math
    if set(scores) != CLASSES or any(not isinstance(v, (int,float)) or not math.isfinite(v) or not 0 <= v <= 1 for v in scores.values()):
        raise ValueError('Expected three finite class scores')
    ordered = sorted(scores, key=scores.get, reverse=True)
    label = ordered[0]; confidence = scores[label]
    accepted = confidence >= threshold and confidence - scores[ordered[1]] >= margin
    return dict(label=label if accepted else 'unknown', proposed_label=label, confidence=confidence,
                scores=scores, accepted=accepted,
                reason='Conditional visual severity estimate' if accepted else 'Ambiguous severity; review the crop')


def assess_severity(crop, findings, folder=None):
    unknown = dict(label='unknown', confidence=None, scores={}, accepted=False)
    if not findings:
        return dict(unknown, reason='No localized damage proposal; the severity model has no healthy class')
    import cv2
    h, w = crop.shape[:2]
    if min(h,w) < 128 or float(cv2.Laplacian(cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY),cv2.CV_64F).var()) < 20:
        return dict(unknown, reason='Vehicle crop is too small or blurred')
    folder = Path(folder or ROOT/'models/damage-severity')
    manifest = severity_manifest(folder)
    if not manifest or not (folder/'best.pt').is_file():
        return dict(unknown, reason='Severity model is training or is not installed')
    if manifest.get('task') != 'visual_damage_severity' or set(manifest.get('classes',[])) != CLASSES:
        return dict(unknown, reason='Incompatible severity model manifest')
    model = load_classifier(str(folder/'best.pt'),manifest['sha256'])
    pred = model.predict(crop, device='cpu', imgsz=224, verbose=False)[0]
    scores = {model.names[i]:float(v) for i,v in enumerate(pred.probs.data.cpu().tolist())}
    answer = interpret_scores(scores, manifest['confidence_threshold'], manifest['minimum_margin'])
    return dict(answer, model_sha256=manifest['sha256'], version=manifest['version'],
                scope='Visible exterior damage only; not repair cost, crash causation or roadworthiness')
