"""Fetch a pinned CC0 HITL dataset and convert polygons to YOLO boxes.

HF mirror directory names are swapped: the 814 damage images are inside
'Car parts dataset'. Actual annotation classes are checked before conversion.
No unrelated source code or private images are downloaded.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import random
import shutil
import urllib.parse
import urllib.request
from collections import Counter
from PIL import Image
import numpy as np
from src.vision import write_json

REPO='DrBimmer/car-parts-and-damage-dataset'
REVISION='2dbf46f7e23eb0d6f551d38e4f77a11fe9d045b9'
PREFIX='Car parts dataset/File1/'
NAMES=['Dent','Cracked','Scratch','Flaking','Broken part','Paint chip','Missing part','Corrosion']


def fetch(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'IIM-academic-dataset-preparation/1.0'}),timeout=45) as response:
                data=response.read(16*1024*1024+1)
                if len(data)>16*1024*1024:raise ValueError('Individual source file too large')
                return data
        except OSError:
            if attempt==2:raise


def dhash(image):
    a=np.asarray(image.convert('L').resize((9,8)))
    return sum(int(v)<<i for i,v in enumerate((a[:,1:]>a[:,:-1]).ravel()))


def convert_annotation(annotation):
    w=annotation['size']['width'];h=annotation['size']['height'];lines=[]
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v<=0 for v in (w,h)):
        raise ValueError('Invalid annotation dimensions')
    for obj in annotation['objects']:
        if obj['classTitle'] not in NAMES:raise ValueError('Non-damage class found: '+obj['classTitle'])
        if obj['geometryType']!='polygon':raise ValueError('Unsupported annotation geometry')
        points=obj['points']['exterior']
        if len(points)<3:raise ValueError('Degenerate polygon')
        if any(len(p)!=2 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in p) for p in points):
            raise ValueError('Invalid polygon coordinate')
        xs=[min(w,max(0,float(p[0]))) for p in points];ys=[min(h,max(0,float(p[1]))) for p in points]
        x,y,r,b=min(xs),min(ys),max(xs),max(ys)
        if r<=x or b<=y:raise ValueError('Empty damage polygon')
        cls=NAMES.index(obj['classTitle']);lines.append(f'{cls} {(x+r)/2/w:.8f} {(y+b)/2/h:.8f} {(r-x)/w:.8f} {(b-y)/h:.8f}')
    return lines


def assign_splits(items, previous=None):
    """Group near duplicates and retain old holdouts; quarantine split conflicts.

    Stratification uses annotation counts, never prediction/test performance.
    Source vehicle identity remains unknown despite this image-level grouping.
    """
    anchors={i['source_sha256']:i['split'] for i in (previous or {}).get('images',[])}
    parent=list(range(len(items)))
    def find(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,a in enumerate(items):
        for j,b in enumerate(items[:i]):
            if a['source_sha256']==b['source_sha256'] or (a['dhash']^b['dhash']).bit_count()<=6:
                parent[find(i)]=find(j)
    groups={}
    for i in range(len(items)):groups.setdefault(find(i),[]).append(i)
    class_totals=Counter()
    for item in items:class_totals.update(item.get('class_counts',{}))
    ratios={'train':.7,'val':.15,'test':.15}
    sizes=Counter();support={s:Counter() for s in ratios};pending=[]
    def apply(ids,split):
        for i in ids:
            items[i].update(split=split,near_duplicate_group=find(i))
            sizes[split]+=1
            if split in support:support[split].update(items[i].get('class_counts',{}))
    for ids in groups.values():
        if any(items[i].get('invalid_annotation') for i in ids):
            apply(ids,'quarantine')
            for i in ids:items[i]['exclusion_reason']='Invalid source annotation or its near-duplicate group'
            continue
        locked={anchors[items[i]['source_sha256']] for i in ids if items[i]['source_sha256'] in anchors}
        if len(locked)>1:
            apply(ids,'quarantine')
            for i in ids:items[i]['exclusion_reason']='Near-duplicate group crosses previously locked splits'
        elif locked:apply(ids,next(iter(locked)))
        else:pending.append(ids)
    rng=random.Random(42);rng.shuffle(pending)
    pending.sort(key=lambda ids:min([class_totals[k] for i in ids for k in items[i].get('class_counts',{})] or [10**9]))
    for ids in pending:
        classes={k for i in ids for k in items[i].get('class_counts',{})}
        def score(split):
            ratio=ratios[split]
            class_deficit=sum(max(0,ratio*class_totals[k]-support[split][k])/(ratio*class_totals[k]+1) for k in classes)/max(1,len(classes))
            image_deficit=(ratio*len(items)-sizes[split])/max(1,ratio*len(items))
            return class_deficit+.5*image_deficit
        apply(ids,max(ratios,key=score))
    return dict(sizes)


def prepare(out,limit=128,preserve=None,max_edge=960,resume=False,workers=8):
    out=Path(out)
    if out.exists() and not resume:raise ValueError('Use a new dataset folder or --resume for an interrupted download')
    if (out/'data.yaml').exists():raise ValueError('This dataset is already complete; preserve it')
    if shutil.disk_usage(out.parent).free<600*1024**2:raise ValueError('At least 600 MB free required for this bounded pilot')
    previous=json.loads((Path(preserve)/'provenance.json').read_text()) if preserve else None
    listing=json.loads(fetch(f'https://huggingface.co/api/datasets/{REPO}/tree/{REVISION}/'+urllib.parse.quote(PREFIX+'ann')+'?limit=1000'))
    paths=sorted(item['path'] for item in listing if item['type']=='file' and item['path'].endswith('.json'))
    random.Random(42).shuffle(paths);paths=paths[:limit]
    out.mkdir(parents=True,exist_ok=resume);cache=out/'prepared';cache.mkdir(exist_ok=resume)
    config=dict(revision=REVISION,paths=paths,max_edge=max_edge,preserve_sha256=hashlib.sha256((Path(preserve)/'provenance.json').read_bytes()).hexdigest() if preserve else None)
    if (out/'download-config.json').exists() and json.loads((out/'download-config.json').read_text())!=config:
        raise ValueError('Resume configuration does not match original download')
    write_json(out/'download-config.json',config)
    def one(index_path):
        i,path=index_path
        name=f'hitl-{i:04d}';checkpoint=cache/(name+'.json')
        if checkpoint.is_file() and (cache/(name+'.jpg')).is_file() and (cache/(name+'.txt')).is_file():
            try:
                item=json.loads(checkpoint.read_text())
                if item['processed_sha256']==hashlib.sha256((cache/(name+'.jpg')).read_bytes()).hexdigest():return item
            except (ValueError,KeyError):pass
        url=f'https://huggingface.co/datasets/{REPO}/resolve/{REVISION}/'
        annotation_bytes=fetch(url+urllib.parse.quote(path));annotation=json.loads(annotation_bytes)
        annotation_error=None
        try:labels=convert_annotation(annotation)
        except ValueError as exc:labels=[];annotation_error=str(exc)
        image_path=path.replace('/ann/','/img/')[:-5];image_bytes=fetch(url+urllib.parse.quote(image_path))
        image=Image.open(BytesIO(image_bytes)).convert('RGB')
        if image.size!=(annotation['size']['width'],annotation['size']['height']):raise ValueError('Annotation/image size mismatch')
        source_sha=hashlib.sha256(image_bytes).hexdigest();perceptual=dhash(image)
        image.thumbnail((max_edge,max_edge))
        image.save(cache/(name+'.jpg'),quality=90);(cache/(name+'.txt')).write_text('\n'.join(labels)+'\n' if labels else '')
        item=dict(id=name,source_image=image_path,source_sha256=source_sha,annotation_sha256=hashlib.sha256(annotation_bytes).hexdigest(),dhash=perceptual,boxes=len(labels),
            processed_sha256=hashlib.sha256((cache/(name+'.jpg')).read_bytes()).hexdigest(),class_counts=dict(Counter(NAMES[int(line.split()[0])] for line in labels)))
        if annotation_error:item['invalid_annotation']=annotation_error
        write_json(checkpoint,item)
        return item
    items=[]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for item in pool.map(one,enumerate(paths)):
            items.append(item)
            if len(items)%16==0:print('Prepared',len(items),'/',len(paths),flush=True)
    counts=assign_splits(items,previous)
    seen={}
    for i,item in enumerate(items):
        split=item['split'];digest=item['processed_sha256']
        if split!='quarantine' and digest in seen:
            item.update(split='quarantine',exclusion_reason='Exact processed image duplicate of '+seen[digest]);counts[split]-=1;counts['quarantine']=counts.get('quarantine',0)+1;split='quarantine'
        else:seen[digest]=item['id']
        for kind,extension in [('images','.jpg'),('labels','.txt')]:
            folder=out/kind/split;folder.mkdir(parents=True,exist_ok=True)
            shutil.move(cache/(item['id']+extension),folder/(item['id']+extension))
        (cache/(item['id']+'.json')).unlink()
    cache.rmdir()
    if not all(counts.get(s,0)>0 for s in ('train','val','test')):raise ValueError('Cannot form three nonempty image-group splits')
    for item in items:item['dhash']=hex(item['dhash'])
    provenance=dict(original_source='https://humansintheloop.org/resources/datasets/car-parts-and-car-damages-dataset/',license='CC0-1.0 (original publisher)',
        mirror='https://huggingface.co/datasets/'+REPO,revision=REVISION,changes='Bounded sample; resized preserving aspect ratio; damage polygons converted to enclosing boxes',
        grouping='Exact SHA / dHash Hamming <=6 groups; no verified vehicle IDs, so new-vehicle generalization is NOT established',
        seed=42,split_counts=dict(counts),images=items,pilot=len(items)<len(listing),
        selected_images=len(items),max_edge=max_edge,locked_previous_splits=config['preserve_sha256'],
        class_counts={s:dict(sum((Counter(item['class_counts']) for item in items if item['split']==s),Counter())) for s in ('train','val','test')})
    write_json(out/'provenance.json',provenance);write_json(out/'classes.json',NAMES)
    (out/'data.yaml').write_text('path: '+json.dumps(str(out.resolve()))+'\ntrain: images/train\nval: images/val\ntest: images/test\nnames: '+json.dumps(NAMES)+'\n')
    print('Dataset:',out,dict(counts),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);p.add_argument('--limit',type=int,default=128);p.add_argument('--preserve-splits',type=Path);p.add_argument('--max-edge',type=int,default=960);p.add_argument('--resume',action='store_true');p.add_argument('--workers',type=int,default=8);a=p.parse_args()
    if not 32<=a.limit<=814:p.error('Limit must be 32..814')
    if not 320<=a.max_edge<=1920:p.error('max-edge must be 320..1920')
    if not 1<=a.workers<=8:p.error('workers must be 1..8')
    prepare(a.out,a.limit,a.preserve_splits,a.max_edge,a.resume,a.workers)
