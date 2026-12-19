"""Build the public source/model download during image creation, not in Git."""
import hashlib
import json
from pathlib import Path
import zipfile

ROOT=Path(__file__).resolve().parent

def build():
    manifest=ROOT/'deployment/public-manifest.json';data=json.loads(manifest.read_text())
    assert data['private_uploads_included'] is False and data['private_reports_included'] is False
    target=ROOT/'deployment/source-code.zip'
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED) as archive:
        for name,checksum in data['files'].items():
            path=ROOT/name
            if path.resolve()==target.resolve():continue
            if not path.resolve().is_relative_to(ROOT) or path.is_symlink():raise ValueError('Invalid source archive path')
            if {'hosted-sessions','_uploads','reports'}.intersection(Path(name).parts):raise ValueError('Private data cannot enter the archive')
            if hashlib.sha256(path.read_bytes()).hexdigest()!=checksum:raise ValueError('Hosting bundle changed: '+name)
            if path.suffix not in {'.mp4','.webm'}:archive.write(path,name)
        archive.write(manifest,'deployment/public-manifest.json')
    print('Public source/model archive ready:',round(target.stat().st_size/2**20,1),'MiB')

if __name__=='__main__':build()
