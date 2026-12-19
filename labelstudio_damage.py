"""Generate local Label Studio tasks or convert reviewed JSON to YOLO labels."""
import argparse,json
from pathlib import Path
from src.damage_data import labeling_config,make_tasks,reviewed_export

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['tasks','export']);p.add_argument('--names',type=Path,required=True,help='JSON class names');p.add_argument('--out',type=Path,required=True);p.add_argument('--root',type=Path);p.add_argument('--images',type=Path);p.add_argument('--labels',type=Path);p.add_argument('--input',type=Path)
    a=p.parse_args();names=json.loads(a.names.read_text())
    if not isinstance(names,list) or not names or any(not isinstance(n,str) or not n for n in names) or len(set(names))!=len(names):p.error('Unique class names required')
    if a.action=='tasks':
        if not a.images or not a.root:p.error('--images and --root required')
        tasks=make_tasks([p for p in a.images.rglob('*') if p.suffix.lower() in {'.jpg','.jpeg','.png'}],names,a.labels,a.root)
        a.out.mkdir(parents=True,exist_ok=False);(a.out/'tasks.json').write_text(json.dumps(tasks,ensure_ascii=False,indent=2));(a.out/'label_config.xml').write_text(labeling_config(names));print(len(tasks),'local tasks written')
    else:
        if not a.input:p.error('--input required')
        print(reviewed_export(json.loads(a.input.read_text()),names,a.out),'reviewed annotations exported')
if __name__=='__main__':main()
