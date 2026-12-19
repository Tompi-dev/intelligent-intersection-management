"""Validated YOLO annotations and explicit human-reviewed Label Studio export.

Based on HumanSignal's documented RectangleLabels interchange protocol.
Predictions are never silently converted to ground truth.
"""
import hashlib
import math
from pathlib import Path
from urllib.parse import quote,urlsplit,parse_qs
from xml.sax.saxutils import escape,quoteattr


def read_boxes(path,names):
    boxes=[]
    for number,line in enumerate(Path(path).read_text().splitlines(),1):
        if not line.strip():continue
        parts=line.split()
        if len(parts)!=5:raise ValueError(f'{path}:{number}: expected YOLO detection boxes, not polygons')
        cls=int(parts[0]);x,y,w,h=map(float,parts[1:])
        if str(cls)!=parts[0] or not 0<=cls<len(names) or not all(math.isfinite(v) for v in (x,y,w,h)) or not (w>0 and h>0 and x-w/2>=-1e-5 and y-h/2>=-1e-5 and x+w/2<=1.00001 and y+h/2<=1.00001):raise ValueError(f'Invalid box at {path}:{number}')
        boxes.append((cls,x,y,w,h))
    return boxes


def labeling_config(names):
    labels=''.join('<Label value='+quoteattr(name)+'/>' for name in names)
    return '<View><Header value="Visible damage only. Predictions are not reviewed ground truth."/><Image name="image" value="$image" zoom="true"/><RectangleLabels name="damage" toName="image">'+labels+'</RectangleLabels><Choices name="review" toName="image" choice="single" required="true"><Choice value="reviewed"/><Choice value="unassessable"/></Choices></View>'


def make_tasks(images,names,labels=None,root=None):
    from PIL import Image
    tasks=[];root=Path(root or '.').resolve()
    for path in sorted(map(Path,images)):
        path=path.resolve()
        if not path.is_relative_to(root):raise ValueError('Images must be inside the configured local document root')
        with Image.open(path) as image:width,height=image.size
        results=[]
        if labels is not None:
            label=Path(labels)/(path.stem+'.txt')
            if not label.is_file():raise ValueError('Missing label: '+str(label))
            for i,(cls,x,y,w,h) in enumerate(read_boxes(label,names)):
                results.append(dict(id=f'box-{i}',from_name='damage',to_name='image',type='rectanglelabels',original_width=width,original_height=height,image_rotation=0,
                    value=dict(x=100*(x-w/2),y=100*(y-h/2),width=100*w,height=100*h,rotation=0,rectanglelabels=[names[cls]])))
        tasks.append(dict(data=dict(image='/data/local-files/?d='+quote(path.relative_to(root).as_posix()),image_sha256=hashlib.sha256(path.read_bytes()).hexdigest()),
            predictions=[dict(model_version='imported-source-labels-awaiting-human-review',result=results)] if labels is not None else []))
    return tasks


def reviewed_export(tasks,names,out):
    out=Path(out)
    if out.exists():raise ValueError('Use a new output directory')
    converted={}
    for task in tasks:
        annotations=[a for a in task.get('annotations',[]) if not a.get('was_cancelled') and not a.get('skipped')]
        if len(annotations)!=1:raise ValueError('Each task needs exactly one resolved human annotation')
        results=annotations[0].get('result',[])
        choices=[r['value'].get('choices',[]) for r in results if r.get('from_name')=='review']
        if choices!=[['reviewed']]:raise ValueError('Unassessable or unreviewed task cannot become a training label')
        parsed=urlsplit(task['data']['image'])
        if parsed.scheme or parsed.netloc or parsed.path!='/data/local-files/':raise ValueError('Only local Label Studio tasks are supported')
        rel=parse_qs(parsed.query).get('d',[''])[0]
        if not rel or '..' in Path(rel).parts or Path(rel).is_absolute():raise ValueError('Unsafe task filename')
        stem=Path(rel).stem
        if stem in converted:raise ValueError('Repeated output filename')
        lines=[]
        for r in results:
            if r.get('type')!='rectanglelabels':continue
            if r.get('from_name')!='damage' or r.get('to_name')!='image':raise ValueError('Unexpected control schema')
            v=r['value'];labels=v.get('rectanglelabels',[])
            if len(labels)!=1 or labels[0] not in names or v.get('rotation',0)!=0:raise ValueError('Unsupported class/rotation')
            x,y,w,h=[float(v[k])/100 for k in ('x','y','width','height')]
            if not all(math.isfinite(n) for n in (x,y,w,h)) or min(x,y)<0 or min(w,h)<=0 or max(x+w,y+h)>1.00001:raise ValueError('Invalid rectangle bounds')
            lines.append(f'{names.index(labels[0])} {x+w/2:.8f} {y+h/2:.8f} {w:.8f} {h:.8f}')
        converted[stem]='\n'.join(lines)+'\n' if lines else ''
    out.mkdir(parents=True)
    for stem,text in converted.items():(out/(stem+'.txt')).write_text(text)
    return len(converted)
