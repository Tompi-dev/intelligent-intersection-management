"""Hosted visitor workspaces. Local mode keeps the existing desktop layout."""
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import threading
import time
from src.vision import ROOT

GUARD=threading.Lock()
COOKIE='iim_workspace'
TOKEN=re.compile(r'^[A-Za-z0-9_-]{43}$')


def enabled():return os.environ.get('IIM_HOSTED')=='1'


def limits():
    return dict(enabled=enabled(),max_upload_mb=50 if enabled() else 500,
                max_clip_seconds=15 if enabled() else 600,retention_hours=6 if enabled() else None,
                free_compute=os.environ.get('IIM_FREE_HOST')=='1',
                source_available=(ROOT/'deployment/source-code.zip').is_file())


def public_origin():
    origin=os.environ.get('IIM_PUBLIC_ORIGIN','').rstrip('/')
    if not origin and os.environ.get('RAILWAY_PUBLIC_DOMAIN'):
        origin='https://'+os.environ['RAILWAY_PUBLIC_DOMAIN']
    if not origin and os.environ.get('RENDER_EXTERNAL_URL'):
        origin=os.environ['RENDER_EXTERNAL_URL'].rstrip('/')
    return origin


def request_root(handler,local_root):
    if not enabled():return Path(local_root)
    cached=getattr(handler,'_workspace_root',None)
    if cached is not None:return cached
    base=Path(os.environ.get('IIM_SESSION_DIR',str(ROOT/'artifacts/hosted-sessions')))
    # Inspection exports deliberately stay inside the configured artifacts root.
    if not base.resolve().is_relative_to((ROOT/'artifacts').resolve()):
        raise ValueError('Hosted workspaces must remain within project artifacts')
    cookie=SimpleCookie()
    try:cookie.load(handler.headers.get('Cookie',''))
    except Exception:cookie=SimpleCookie()
    token=cookie[COOKIE].value if COOKIE in cookie else ''
    with GUARD:
        base.mkdir(parents=True,exist_ok=True)
        if TOKEN.fullmatch(token) and (base/token).is_dir() and time.time()-(base/token).stat().st_mtime>6*3600:
            shutil.rmtree(base/token)
        if not TOKEN.fullmatch(token) or not (base/token).is_dir():
            now=time.time()
            for path in base.iterdir():
                if path.is_dir() and TOKEN.fullmatch(path.name) and now-path.stat().st_mtime>6*3600:
                    shutil.rmtree(path)
            if sum(p.is_dir() for p in base.iterdir())>=32:
                raise OSError('All demonstration workspaces are busy; try again later')
            token=secrets.token_urlsafe(32);root=base/token;root.mkdir()
            manifest=ROOT/'deployment/public-manifest.json'
            public=json.loads(manifest.read_text()) if manifest.is_file() else {'runs':[]}
            for name in public['runs']:
                if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}',name):raise ValueError('Invalid public seed')
                source=Path(local_root)/name
                if not source.is_dir():continue
                def copy_file(src,dst):
                    if Path(src).suffix=='.mp4':
                        try:os.link(src,dst);return dst
                        except OSError:pass
                    return shutil.copy2(src,dst)
                shutil.copytree(source,root/name,copy_function=copy_file,
                    ignore=shutil.ignore_patterns('reports','*.log','*.tmp','code'))
            value=f'{COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=21600'
            if public_origin().startswith('https://'):value+='; Secure'
            handler._workspace_cookie=value
        root=base/token;os.utime(root,None)
    handler._workspace_root=root
    return root


def ensure_storage(root,incoming=0):
    if not enabled():return
    # Public MP4s are shared immutable hardlinks, not visitor uploads.
    size=sum(p.stat().st_size for p in Path(root).rglob('*') if p.is_file() and p.stat().st_nlink==1)
    if size+incoming>350*1024**2:raise ValueError('This workspace has reached its 350 MB temporary-storage limit')
    if shutil.disk_usage(root).free<incoming+250*1024**2:raise OSError(28,'Temporary hosting storage is full')
