"""Prepare the pinned, licensed Bhamere visual severity photographs.

Image pixels, never file names, are model inputs. Near duplicates stay together;
contradictory duplicate labels are excluded. Vehicle identities are unavailable.
"""
import argparse
from collections import Counter
import hashlib
from io import BytesIO
import json
from pathlib import Path
import zipfile
from PIL import Image, ImageOps
from prepare_damage_dataset import assign_splits, dhash
from src.vision import write_json

MAPPING = {'01-minor': 'light', '02-moderate': 'medium', '03-severe': 'severe'}


def prepare(archive, out, metadata):
    archive, out = Path(archive), Path(out)
    if out.exists():
        raise ValueError('Choose a fresh immutable dataset directory')
    info = json.loads(Path(metadata).read_text())
    if info.get('licenseName') != 'CC BY-NC-SA 4.0':
        raise ValueError('Review the source licence before preparing these images')
    items, pixels, seen = [], {}, set()
    with zipfile.ZipFile(archive) as z:
        for name in sorted(z.namelist()):
            p = Path(name)
            if p.suffix.lower() not in {'.jpg', '.jpeg', '.png'}:
                continue
            if p.is_absolute() or '..' in p.parts or p.parent.name not in MAPPING:
                raise ValueError('Unexpected source archive layout')
            entry = z.getinfo(name)
            if entry.file_size > 12 * 1024**2:
                raise ValueError('Unexpected image size')
            raw = z.read(name)
            with Image.open(BytesIO(raw)) as im:
                if im.width * im.height > 24_000_000:
                    raise ValueError('Source image exceeds pixel limit')
                image = ImageOps.exif_transpose(im).convert('RGB')
                pixel_hash = hashlib.sha256(str(image.size).encode() + image.tobytes()).hexdigest()
                label = MAPPING[p.parent.name]
                key = (pixel_hash, label)
                if key in seen:
                    continue
                seen.add(key)
                filename = f'{len(items):05d}-{pixel_hash[:12]}.jpg'
                b = BytesIO(); image.save(b, format='JPEG', quality=95)
                pixels[filename] = b.getvalue()
                items.append(dict(filename=filename, source=name, source_sha256=hashlib.sha256(raw).hexdigest(),
                    pixel_sha256=pixel_hash, label=label, dhash=dhash(image),
                    class_counts={label: 1}, width=image.width, height=image.height))
    assign_splits(items)
    groups = {}
    for item in items:
        groups.setdefault(item['near_duplicate_group'], set()).add(item['label'])
    for item in items:
        if len(groups[item['near_duplicate_group']]) > 1:
            item.update(split='quarantine', exclusion_reason='Conflicting labels in a near-duplicate image group')
    out.mkdir(parents=True)
    for item in items:
        if item['split'] == 'quarantine':
            continue
        path = out / item['split'] / item['label'] / item['filename']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pixels[item['filename']])
    counts = {s: dict(Counter(i['label'] for i in items if i['split'] == s))
              for s in ('train', 'val', 'test', 'quarantine')}
    write_json(out / 'provenance.json', dict(
        source='https://www.kaggle.com/datasets/prajwalbhamere/car-damage-severity-dataset',
        author='Prajwal Bhamere', version=info['currentVersionNumber'], licence=info['licenseName'],
        archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(), class_mapping=MAPPING,
        counts=counts, images=items, split_seed=42, near_duplicate_hamming_distance=6,
        limitations=['Source visual labels, not a mechanical or roadworthiness diagnosis',
            'All three classes are damaged: a separate damage-localization gate is required',
            'No verified vehicle, camera or photographer identity separation',
            'Training is on still photographs, not independent road video']))
    print(json.dumps(counts), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--metadata', type=Path, required=True)
    a = p.parse_args()
    prepare(a.archive, a.out, a.metadata)
