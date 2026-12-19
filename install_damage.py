"""Install immutable evaluated weights, then atomically select a local version."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
from src.vision import ROOT, write_json


def install(weights, manifest, version, root=None, activate=False):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', version):
        raise ValueError('Use a short version name with letters, numbers, underscores or hyphens')
    weights, manifest = Path(weights), Path(manifest)
    data = json.loads(manifest.read_text())
    digest = hashlib.sha256(weights.read_bytes()).hexdigest()
    if data.get('task') != 'damage_detection' or digest != data.get('sha256'):
        raise ValueError('Weights do not match the evaluated damage model manifest')
    metrics = data.get('held_out_evaluation') or {}
    if any(not isinstance(metrics.get(k), (float,int)) or not math.isfinite(metrics[k]) or not 0<=metrics[k]<=1
           for k in ('map50','map50_95','precision','recall')):
        raise ValueError('A finite held-out evaluation is required before installation')
    if not data.get('calibration'):
        raise ValueError('Validation-only threshold calibration is required')
    root = Path(root or ROOT/'models/damage')
    folder = root/'versions'/version
    if folder.exists():raise ValueError('This immutable model version already exists')
    folder.mkdir(parents=True)
    shutil.copyfile(weights, folder/'best.pt')
    data.update(version=version)
    source_folder=weights.parent.parent/'source'
    if source_folder.is_dir():
        data['training_source_sha256']={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in source_folder.glob('*.py')}
    if data.get('device')=='mps':
        data.setdefault('limitations',[]).append('MPS reported nondeterministic scatter/index operations; recorded seed does not guarantee byte-identical retraining')
    for key in ('dataset_path','evaluation_path'):
        if data.get(key):
            path=Path(data[key]).resolve()
            if path.is_relative_to(ROOT.resolve()):
                data[key.replace('_path','_relative_path')]=path.relative_to(ROOT.resolve()).as_posix()
    write_json(folder/'model.json', data)
    if activate:
        temporary = root/'active.json.tmp'
        write_json(temporary, dict(version=version,sha256=digest))
        os.replace(temporary, root/'active.json')
    return folder


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--weights',type=Path,required=True)
    p.add_argument('--manifest',type=Path,required=True)
    p.add_argument('--version',required=True)
    p.add_argument('--activate',action='store_true')
    a=p.parse_args()
    print(install(a.weights,a.manifest,a.version,activate=a.activate))
