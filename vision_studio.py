"""Local Vision Studio: video analysis jobs, calibrated profiles and evidence."""
import argparse
import csv
import hashlib
import json
import math
import mimetypes
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import subprocess
import sys
import threading
import shutil
import uuid
import os
from datetime import datetime, timezone
from urllib.parse import urlsplit, parse_qs, unquote
from src.vision import ROOT, fetch_source, load_profile, process, write_json
from src.hosted_runtime import enabled as hosted, limits as hosting_limits, public_origin, request_root, ensure_storage
from src.inference_backend import release_runtime,runtime_info,video_capture

RUNS = ROOT / 'artifacts/vision'
WEB = ROOT / 'vision-web'
LOCK = threading.Lock()
REPORT_PENDING=set()
NAME = re.compile(r'^[a-zA-Z0-9_-]{1,100}$')
MAX_UPLOAD = 500 * 1024 * 1024
MAX_PHOTO = 12 * 1024 * 1024
EXPORT_DAMAGE_DATA = ROOT / 'artifacts/damage-hitl-pilot-v1'
SOURCE_FILES = ['src/vision.py','src/controller.py','src/traffic_analysis.py','src/video_demand.py',
                'src/sumorl_bridge.py','src/vehicle_inspection.py','train_inspection.py',
                'src/damage_detection.py','src/damage_data.py','src/damage_evaluation.py','prepare_damage_dataset.py',
                'train_damage.py','evaluate_damage.py','install_damage.py','labelstudio_damage.py',
                'src/damage_video.py','src/damage_photo.py','src/damage_severity.py','prepare_severity.py','train_severity.py',
                'src/damage_reporting.py','src/vehicle_report_documents.py','src/number_plates.py',
                'src/onnx_yolo.py','src/inference_backend.py','export_hosted_onnx.py']


def damage_dataset():
    from src.damage_detection import active_model_folder
    metadata=active_model_folder()/'model.json'
    data=json.loads(metadata.read_text()) if metadata.is_file() else {}
    folder=ROOT/data['dataset_relative_path'] if data.get('dataset_relative_path') else Path(data.get('dataset_path',str(EXPORT_DAMAGE_DATA)))
    if not folder.resolve().is_relative_to((ROOT/'artifacts').resolve()):
        raise ValueError('Damage examples must be stored inside project artifacts')
    return folder


def select_runs(runs=None):
    return Path(runs) if runs is not None else RUNS


def uploads(runs=None):
    return select_runs(runs) / '_uploads'


def inspect_upload(folder, filename):
    """Decode the input before making it available to the inference worker."""
    import cv2
    cap = video_capture(folder / 'input.video')
    try:
        ok, frame = cap.read()
        if not ok or frame is None:
            raise ValueError('This file cannot be decoded as a video. Try MP4 / H.264.')
        h, w = frame.shape[:2]
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if not cv2.imwrite(str(folder / 'poster.jpg'), frame):
            raise ValueError('Cannot create video preview')
        data = dict(id=folder.name, title=filename, width=w, height=h,
                    duration_s=round(count / fps, 2) if fps > 0 and count > 0 else None)
        write_json(folder / 'metadata.json', data)
        return data
    finally:
        cap.release()


def benchmark_job(run,runs=None):
    RUNS=select_runs(runs)
    folder = RUNS / run
    status = folder / 'sumo-status.json'
    try:
        write_json(status, dict(state='processing', message='Running four policies on three paired seeds…'))
        with (folder / 'sumo-job.log').open('w') as log:
            subprocess.run([sys.executable, '-u', '-m', 'src.vision_sumo', '--run', str(folder),
                '--out', str(folder / 'sumo'), '--assume-unobserved-zero'], cwd=ROOT,
                stdout=log, stderr=subprocess.STDOUT, check=True)
        write_json(status, dict(state='complete', message='12 SUMO runs complete. See assumptions below.'))
    except Exception as exc:
        write_json(status, dict(state='error', message='Benchmark failed: ' + str(exc)))
    finally:
        release_runtime();LOCK.release()


def connected_control(run, allow_partial,runs=None):
    RUNS=select_runs(runs)
    """Append an immutable experiment; existing submitted runs are untouched."""
    folder = RUNS / run
    name = 'control-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    status = folder / 'control-status.json'
    write_json(status, dict(state='processing', experiment=name, message='Video counts → identical demand → SUMO-RL / native baselines'))
    try:
        cmd = [sys.executable, '-u', '-m', 'src.integrated_control', '--run', str(folder), '--out', str(folder/name)]
        if allow_partial:
            cmd.append('--assume-unobserved-zero')
        with (folder/(name+'.log')).open('w') as log:
            subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
        write_json(status, dict(state='complete', experiment=name, message='Connected pipeline complete: 4 policies × 3 paired seeds'))
    except Exception as exc:
        write_json(status, dict(state='error', experiment=name, message='Control experiment failed: '+str(exc)+'. '+(folder/(name+'.log')).read_text()[-1200:]))
        raise


def control_job(run, allow_partial,runs=None):
    RUNS=select_runs(runs)
    try:
        connected_control(run, allow_partial,RUNS)
    except Exception:
        pass  # Detail is retained in control-status and the immutable experiment log.
    finally:
        release_runtime();LOCK.release()


def job(run, payload,runs=None):
    RUNS=select_runs(runs)
    out = RUNS / run
    analysis_finished = False
    try:
        if payload.get('upload'):
            folder = uploads(RUNS) / payload['upload']
            metadata = json.loads((folder / 'metadata.json').read_text())
            video = folder / 'input.video'
            source = dict(title=metadata['title'], author='User-provided local video',
                          page='Local upload: ' + metadata['title'], license='User-provided; rights not verified',
                          license_url='', filename=metadata['title'])
        else:
            video, source = fetch_source(payload['source'])
        profile_path = RUNS / (run + '-profile.json')
        write_json(profile_path, payload['profile'])
        load_profile(profile_path)
        process(video, profile_path, out, source, sample_fps=5 if payload.get('upload') or payload.get('source')=='aerial' else 10,
                device='cpu', max_seconds=payload.get('max_seconds') or source.get('default_max_seconds'))
        analysis_finished = True
        release_runtime()
        if payload.get('run_control'):
            write_json(out/'status.json', dict(state='processing', progress=1, message='YOLO11 finished. Running connected SUMO-RL experiment…'))
            connected_control(run, payload.get('assume_unobserved_zero') is True,RUNS)
            write_json(out/'status.json', dict(state='complete', progress=1, message='Video and connected control experiment complete'))
    except Exception as exc:
        out.mkdir(parents=True, exist_ok=True)
        write_json(out / 'status.json', dict(state='complete' if analysis_finished else 'error',
            message=('Video complete; control experiment failed: ' if analysis_finished else '')+str(exc),
            progress=1 if analysis_finished else 0))
    finally:
        release_runtime();LOCK.release()


def damage_video_job(run, payload,runs=None):
    RUNS=select_runs(runs)
    out=RUNS/run
    try:
        from src.damage_video import process_damage_video, source_video
        if payload.get('upload'):
            folder=uploads(RUNS)/payload['upload']
            metadata=json.loads((folder/'metadata.json').read_text())
            video=folder/'input.video'
            source=dict(title=metadata['title'],author='User-provided local video',page='Local upload',
                license='User-provided; rights not verified',license_url='',scene='User video; scene is not verified')
        else:
            video,source=source_video(payload['source'])
        process_damage_video(video,out,source,max_seconds=payload.get('max_seconds',15))
    except Exception as exc:
        out.mkdir(parents=True,exist_ok=True)
        write_json(out/'status.json',dict(state='error',progress=0,message=str(exc)))
    finally:
        release_runtime();LOCK.release()


def damage_photo_job(run,raw,filename,scope,runs=None):
    out=select_runs(runs)/run
    try:
        from src.damage_photo import process_damage_photo
        process_damage_photo(raw,out,filename,scope)
    except Exception as exc:
        out.mkdir(parents=True,exist_ok=True)
        write_json(out/'status.json',dict(state='error',progress=0,message=str(exc)))
    finally:
        release_runtime();LOCK.release()


def damage_report_job(run,name,payload,runs=None):
    RUNS=select_runs(runs)
    out=RUNS/run/'reports'/name
    try:
        from src.damage_reporting import make_report_bundle
        make_report_bundle(RUNS/run,out,mode=payload.get('mode','candidates'),
            track_id=payload.get('track_id'),reviews=payload.get('reviews',{}),
            rk_confirmed=payload.get('rk_confirmed',False),review_mode=payload.get('review_mode','visual'))
    except Exception as exc:
        out.mkdir(parents=True,exist_ok=True)
        write_json(out/'status.json',dict(state='error',progress=0,message=str(exc)))
    finally:
        REPORT_PENDING.discard((run,name));release_runtime();LOCK.release()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(WEB), **kw)

    def json(self, code, data):
        content = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers(); self.wfile.write(content)

    def do_GET(self):
        url = urlsplit(self.path)
        try:
            if url.path in {'/api/health','/source-code.zip'}:RUNS=select_runs()
            else:RUNS=request_root(self,select_runs())
        except OSError as exc:
            self.json(503,{'error':str(exc)});return
        except ValueError as exc:
            self.json(500,{'error':str(exc)});return
        if url.path == '/api/health':
            self.json(200, dict(app='intersection-vision-studio', version=10, busy=LOCK.locked(),hosting=hosting_limits()))
        elif url.path == '/source-code.zip':
            path=ROOT/'deployment/source-code.zip'
            if path.is_file():self.send_file(path)
            else:self.send_error(404)
        elif url.path == '/api/damage/report-options':
            from src.damage_reporting import rules
            self.json(200,rules())
        elif url.path == '/api/damage/report-status':
            args=parse_qs(url.query);run=args.get('run',[''])[0];name=args.get('report',[''])[0]
            if not NAME.fullmatch(run) or not NAME.fullmatch(name):
                self.json(400,{'error':'Invalid report identifier'});return
            path=RUNS/run/'reports'/name/'status.json'
            if path.is_file():self.json(200,json.loads(path.read_text()))
            elif (run,name) in REPORT_PENDING:self.json(200,dict(state='processing',progress=0,message='Preparing report'))
            else:self.json(404,{'error':'Report not found'})
        elif url.path == '/api/damage-videos':
            from src.damage_video import catalog, PUBLIC
            from src.damage_severity import severity_manifest
            videos={key:dict(source,installed=(PUBLIC/source['filename']).is_file()) for key,source in catalog().items()}
            runs=[]
            for path in sorted(RUNS.glob('*/damage-video.json'),key=lambda p:p.stat().st_mtime,reverse=True):
                data=json.loads(path.read_text())
                runs.append(dict(id=path.parent.name,title=data['source']['title'],summary=data['summary'],source_id=data['source'].get('id'),media_kind=data.get('media_kind','video')))
            folder=ROOT/'artifacts/train-severity-v1'
            history=[]
            if (folder/'results.csv').is_file():
                for row in csv.DictReader((folder/'results.csv').read_text().splitlines()):
                    history.append({k:float(row[v]) for k,v in [('epoch','epoch'),('accuracy','metrics/accuracy_top1')]})
            self.json(200,dict(sources=videos,runs=runs,severity_model=severity_manifest(),
                severity_training=dict(epochs=20,history=history,complete=(folder/'model.json').is_file()),busy=LOCK.locked(),hosting=hosting_limits()))
        elif url.path == '/api/source':
            name=parse_qs(url.query).get('name',[''])[0]
            if name not in SOURCE_FILES:
                self.json(400,{'error':'Choose an allowlisted project script'});return
            self.json(200,dict(name=name,code=(ROOT/name).read_text(),note='Current source; recorded runs retain separate source hashes'))
        elif url.path == '/api/technical':
            import platform
            import os
            from src.vehicle_inspection import TASKS
            from src.damage_detection import active_model_folder
            damage_manifest=active_model_folder()/'model.json'
            damage=json.loads(damage_manifest.read_text()) if damage_manifest.is_file() else None
            self.json(200,dict(python=platform.python_version(),platform=platform.system(),architecture=platform.machine(),
                logical_cpus=os.cpu_count(),inference_device='cpu',scripts=SOURCE_FILES,
                inference_backend=runtime_info(),
                allocated_cpus=os.environ.get('RENDER_CPU_COUNT'),
                inspection={task:dict(**spec,installed=(ROOT/'models/inspection'/task/'model.json').is_file()) for task,spec in TASKS.items()},
                damage=damage,
                gpu_server_configured=False))
        elif url.path == '/api/damage-examples':
            self.json(200,dict(examples=[p.name for p in sorted((damage_dataset()/'images/test').glob('*.jpg'))],
                note='Held-out pilot images. All examples are listed; predictions can be wrong.'))
        elif url.path == '/api/damage-training':
            folder=ROOT/'artifacts/train-damage-full-v2'
            history=[]
            if (folder/'results.csv').is_file():
                for row in csv.DictReader((folder/'results.csv').read_text().splitlines()):
                    try:
                        point={k:float(row[key]) for k,key in [('epoch','epoch'),('time_s','time'),('map50','metrics/mAP50(B)'),('map50_95','metrics/mAP50-95(B)')]}
                        if all(math.isfinite(v) for v in point.values()):history.append(point)
                    except (ValueError,TypeError,KeyError):continue
            trained=(folder/'model.json').is_file()
            from src.damage_detection import active_model_folder
            manifest=active_model_folder()/'model.json'
            active=json.loads(manifest.read_text()).get('version','pilot-v1') if manifest.is_file() else None
            self.json(200,dict(state='trained' if trained else 'training' if folder.exists() else 'not_started',
                experiment='train-damage-full-v2',epochs=30,device='Apple Metal / MPS',history=history,active_version=active))
        elif url.path == '/api/damage-report':
            from src.damage_detection import active_model_folder
            manifest=active_model_folder()/'model.json'
            data=json.loads(manifest.read_text()) if manifest.is_file() else {}
            path=ROOT/data['evaluation_relative_path'] if data.get('evaluation_relative_path') else Path(data.get('evaluation_path',str(ROOT/'artifacts/evaluate-damage-full-v2')))
            if not path.resolve().is_relative_to((ROOT/'artifacts').resolve()):
                self.json(400,{'error':'Evaluation must be inside project artifacts'});return
            report=path/'comparison.json'
            paired=path/'paired-f1-ci.json'
            self.json(200,dict(available=report.is_file(),comparison=json.loads(report.read_text()) if report.is_file() else None,
                paired=json.loads(paired.read_text()) if paired.is_file() else None))
        elif url.path == '/api/catalog':
            runs = []
            for p in sorted(RUNS.glob('*/result.json'), key=lambda p: p.stat().st_mtime, reverse=True):
                data = json.loads(p.read_text())
                runs.append(dict(id=p.parent.name, title=data['source']['title'],
                    summary=data['summary'], source_id=data['profile'].get('source_id')))
            self.json(200, dict(runs=runs, sources=json.loads((ROOT / 'vision/sources.json').read_text()),
                profiles={p.stem: json.loads(p.read_text()) for p in (ROOT / 'vision').glob('*.json')
                          if p.name not in {'sources.json','damage-sources.json'}}, busy=LOCK.locked(),hosting=hosting_limits()))
        elif url.path == '/api/traffic-analysis':
            name=parse_qs(url.query).get('run',[''])[0]
            if not NAME.fullmatch(name):
                self.json(400, {'error':'Invalid run'}); return
            path=RUNS/name/'result.json'
            if not path.is_file():
                self.json(404, {'error':'Analysis not found'}); return
            try:
                from src.traffic_analysis import build_traffic_analysis
                self.json(200,build_traffic_analysis(json.loads(path.read_text())))
            except ValueError as exc:
                self.json(409,{'error':str(exc)})
        elif url.path == '/api/control-status':
            name = parse_qs(url.query).get('run', [''])[0]
            if not NAME.fullmatch(name):
                self.json(400, {'error':'Invalid run'}); return
            folder = RUNS/name
            status = folder/'control-status.json'
            data = json.loads(status.read_text()) if status.is_file() else dict(state='idle', message='No connected experiment yet')
            experiment = data.get('experiment','')
            if NAME.fullmatch(experiment):
                for filename,key in [('progress.json','progress'),('comparison.json','comparison'),('demand/demand-validation.json','demand'),('manifest.json','manifest')]:
                    path=folder/experiment/filename
                    if path.is_file():data[key]=json.loads(path.read_text())
            self.json(200,data)
        elif url.path == '/api/status':
            name = parse_qs(url.query).get('run', [''])[0]
            if not NAME.fullmatch(name):
                self.json(400, {'error': 'Invalid run'}); return
            p = RUNS / name / 'status.json'
            self.json(200, json.loads(p.read_text()) if p.exists() else dict(state='downloading', progress=0, message='Downloading source video'))
        elif url.path.startswith('/uploads/'):
            parts = url.path.split('/')
            if len(parts) != 4 or not NAME.fullmatch(parts[2]) or parts[3] not in {'poster.jpg', 'metadata.json'}:
                self.send_error(404); return
            path = uploads(RUNS) / parts[2] / parts[3]
            if not path.is_file():
                self.send_error(404); return
            self.send_file(path)
        elif url.path.startswith('/runs/'):
            parts = unquote(url.path).split('/')
            if len(parts) < 4 or not NAME.fullmatch(parts[2]):
                self.send_error(404); return
            folder = (RUNS / parts[2]).resolve()
            path = folder.joinpath(*parts[3:]).resolve()
            if not path.is_relative_to(folder) or not path.is_file() or path.suffix not in {'.json', '.csv', '.mp4', '.jpg', '.html', '.xml', '.pdf', '.docx', '.zip'}:
                self.send_error(404); return
            self.send_file(path)
        else:
            super().do_GET()

    def send_file(self, path):
        size = path.stat().st_size
        start, end = 0, size - 1
        range_header = self.headers.get('Range')
        if range_header:
            match = re.fullmatch(r'bytes=(\d+)-(\d*)', range_header)
            if not match:
                self.send_error(416); return
            start = int(match[1]); end = min(int(match[2]), end) if match[2] else end
            if start > end:
                self.send_response(416); self.send_header('Content-Range', f'bytes */{size}'); self.end_headers(); return
        self.send_response(206 if range_header else 200)
        self.send_header('Content-Type', mimetypes.guess_type(path)[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(end - start + 1))
        self.send_header('Accept-Ranges', 'bytes')
        if range_header:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        try:
            with path.open('rb') as f:
                f.seek(start); remaining = end - start + 1
                while remaining:
                    chunk = f.read(min(256 * 1024, remaining))
                    if not chunk: break
                    self.wfile.write(chunk); remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        hosts = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        expected=public_origin() if hosted() else ''
        if expected:hosts.add(urlsplit(expected).netloc)
        origin = self.headers.get('Origin')
        if self.headers.get('Host') not in hosts or (origin and ((expected and origin.rstrip('/')!=expected) or (not expected and urlsplit(origin).netloc not in hosts))):
            self.json(403, {'error': 'Use this studio origin'}); return
        try:
            RUNS=request_root(self,select_runs())
            ensure_storage(RUNS)
            length = int(self.headers.get('Content-Length', 0))
            if urlsplit(self.path).path == '/api/damage/photo-analysis':
                if not 0 < length <= MAX_PHOTO:
                    self.json(413, {'error':'Choose a JPG, PNG or WebP photo up to 12 MB'});return
                args=parse_qs(urlsplit(self.path).query)
                scope=args.get('scope',['closeup'])[0]
                if scope not in {'closeup','scene'}:raise ValueError('Choose closeup or scene photo scope')
                filename=args.get('filename',['vehicle-photo.jpg'])[0].replace('\\','/').split('/')[-1][:200]
                if not LOCK.acquire(blocking=False):
                    self.json(409,{'error':'Wait for current processing to finish'});return
                try:
                    ensure_storage(RUNS,length)
                    raw=self.rfile.read(length)
                    if len(raw)!=length:raise ValueError('Photo upload was interrupted')
                    run='damage-photo-'+uuid.uuid4().hex
                    out=RUNS/run;out.mkdir()
                    write_json(out/'status.json',dict(state='processing',progress=0,message='Photo received; starting analysis…'))
                    worker=threading.Thread(target=damage_photo_job,args=(run,raw,filename,scope,RUNS),daemon=True)
                    worker.start()
                except Exception:
                    LOCK.release();raise
                self.json(202,dict(run=run));return
            if urlsplit(self.path).path == '/api/damage/photo':
                if not 0 < length <= MAX_PHOTO:
                    self.json(413, {'error': 'Choose a JPG, PNG or WebP photo up to 12 MB'}); return
                if not LOCK.acquire(blocking=False):
                    self.json(409, {'error': 'Wait for current processing to finish'}); return
                try:
                    from src.damage_detection import decode_photo, save_assessment
                    raw=self.rfile.read(length)
                    if len(raw)!=length:raise ValueError('Photo upload was interrupted')
                    frame=decode_photo(raw)
                    name='damage-'+uuid.uuid4().hex
                    result=save_assessment(frame,RUNS/name,source=dict(kind='local_photo',sha256=hashlib.sha256(raw).hexdigest()))
                    self.json(201,dict(folder=name,**result))
                finally:release_runtime();LOCK.release()
                return
            if urlsplit(self.path).path == '/api/upload':
                if not 0 < length <= hosting_limits()['max_upload_mb']*1024**2:
                    self.json(413, {'error': f"Choose a video up to {hosting_limits()['max_upload_mb']} MB"}); return
                filename = parse_qs(urlsplit(self.path).query).get('filename', ['video'])[0]
                filename = filename.replace('\\', '/').split('/')[-1][:200]
                if Path(filename).suffix.lower() not in {'.mp4', '.mov', '.m4v', '.webm', '.avi', '.mkv'}:
                    raise ValueError('Choose an MP4, MOV, M4V, WebM, AVI or MKV video')
                ensure_storage(RUNS,length)
                if not LOCK.acquire(blocking=False):
                    self.json(409, {'error': 'Wait for the current upload or analysis to finish'}); return
                folder = uploads(RUNS) / ('upload-' + uuid.uuid4().hex)
                try:
                    folder.mkdir(parents=True)
                    with (folder / 'input.video').open('wb') as f:
                        remaining = length
                        while remaining:
                            chunk = self.rfile.read(min(1024 * 1024, remaining))
                            if not chunk:
                                raise ValueError('Video upload was interrupted')
                            f.write(chunk); remaining -= len(chunk)
                    metadata = inspect_upload(folder, filename)
                except Exception:
                    shutil.rmtree(folder, ignore_errors=True)
                    raise
                finally:LOCK.release()
                self.json(201, metadata); return
            if not 0 < length < 100_000 or self.headers.get_content_type() != 'application/json':
                raise ValueError('A small JSON request is required')
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload,dict):raise ValueError('A JSON object is required')
            if hosted() and urlsplit(self.path).path in {'/api/analyse','/api/damage/video'}:
                seconds=payload.get('max_seconds')
                if seconds is None:payload['max_seconds']=15
                elif isinstance(seconds,bool) or not isinstance(seconds,(int,float)) or not math.isfinite(seconds) or not 1<=seconds<=15:
                    raise ValueError('Hosted analysis is limited to the first 15 seconds per video')
            if urlsplit(self.path).path == '/api/damage/reports':
                from src.damage_reporting import prepare_reviews
                run=payload.get('run','')
                if not isinstance(run,str) or not NAME.fullmatch(run) or not (RUNS/run/'damage-video.json').is_file():
                    raise ValueError('Choose a completed damage video analysis')
                if payload.get('mode','candidates') not in {'single','candidates','all'}:
                    raise ValueError('Choose a report mode')
                reviews=payload.get('reviews',{})
                if not isinstance(reviews,dict):raise ValueError('Reviews must map track IDs to review fields')
                analysis=json.loads((RUNS/run/'damage-video.json').read_text())
                known={str(t['id']) for t in analysis['tracks']}
                if set(reviews)-known:raise ValueError('Review refers to a subject outside this analysis')
                mode=payload.get('mode','candidates')
                if mode=='single':
                    identity=payload.get('track_id')
                    if isinstance(identity,bool) or not isinstance(identity,int) or str(identity) not in known:
                        raise ValueError('Choose a subject from this analysis')
                    selected={str(identity)}
                else:selected={str(t['id']) for t in analysis['tracks'] if mode=='all' or t['candidate_damage']}
                prepare_reviews(reviews,payload.get('review_mode','visual'),selected)
                if not isinstance(payload.get('rk_confirmed',False),bool):raise ValueError('Jurisdiction confirmation must be boolean')
                if not LOCK.acquire(blocking=False):
                    self.json(409,{'error':'Wait for current processing to finish'});return
                name='report-'+uuid.uuid4().hex
                REPORT_PENDING.add((run,name))
                threading.Thread(target=damage_report_job,args=(run,name,payload,RUNS),daemon=True).start()
                self.json(202,dict(run=run,report=name));return
            if urlsplit(self.path).path == '/api/damage/video':
                from src.damage_video import source_video
                from src.damage_severity import severity_manifest
                upload=payload.get('upload')
                if bool(upload)==bool(payload.get('source')):
                    raise ValueError('Choose exactly one catalog video or local upload')
                if upload:
                    if not isinstance(upload,str) or not NAME.fullmatch(upload) or not (uploads(RUNS)/upload/'metadata.json').is_file():
                        raise ValueError('Attach a video using the upload button first')
                else:source_video(payload.get('source'))
                seconds=payload.get('max_seconds',15)
                if isinstance(seconds,bool) or not isinstance(seconds,(int,float)) or not math.isfinite(seconds) or not 1<=seconds<=60:
                    raise ValueError('Choose 1–60 seconds')
                if not severity_manifest():
                    raise ValueError('The severity classifier is still training. Its progress appears in Vehicle damage.')
                if not LOCK.acquire(blocking=False):
                    self.json(409,{'error':'Wait for the current analysis to finish'});return
                name='damage-video-'+uuid.uuid4().hex
                threading.Thread(target=damage_video_job,args=(name,payload,RUNS),daemon=True).start()
                self.json(202,dict(run=name));return
            if urlsplit(self.path).path in {'/api/damage/frame','/api/damage/example'}:
                from src.damage_detection import save_assessment, read_video_frame
                import cv2
                if urlsplit(self.path).path.endswith('/frame'):
                    run=payload.get('run','')
                    if not isinstance(run,str) or not NAME.fullmatch(run) or not (RUNS/run/'result.json').is_file():
                        raise ValueError('Choose a completed video analysis')
                    frame=read_video_frame(RUNS/run/'video.mp4',payload.get('time_s'))
                    source=dict(kind='video_frame',run=run,time_s=payload['time_s'])
                else:
                    filename=payload.get('example','')
                    if not isinstance(filename,str) or not NAME.fullmatch(Path(filename).stem) or Path(filename).name!=filename or Path(filename).suffix!='.jpg':
                        raise ValueError('Choose a listed held-out example')
                    path=damage_dataset()/'images/test'/filename
                    if not path.is_file():raise ValueError('Example not found')
                    frame=cv2.imread(str(path))
                    source=dict(kind='held_out_dataset_example',image=filename)
                if not LOCK.acquire(blocking=False):
                    self.json(409, {'error': 'Wait for current processing to finish'});return
                try:
                    name='damage-'+uuid.uuid4().hex
                    result=save_assessment(frame,RUNS/name,source=source)
                    self.json(201,dict(folder=name,**result))
                finally:release_runtime();LOCK.release()
                return
            if urlsplit(self.path).path == '/api/inspect':
                run=payload.get('run','')
                if not isinstance(run,str) or not NAME.fullmatch(run) or not (RUNS/run/'result.json').is_file():
                    raise ValueError('Choose a completed video analysis')
                if not LOCK.acquire(blocking=False):
                    self.json(409,{'error':'Wait for current processing to finish'});return
                try:
                    from src.vehicle_inspection import inspect_frame
                    name='inspection-'+uuid.uuid4().hex
                    result=inspect_frame(RUNS/run/'video.mp4',payload.get('time_s'),payload.get('regions',{}),RUNS/run/name)
                    self.json(200,dict(folder=name,**result))
                finally:release_runtime();LOCK.release()
                return
            if urlsplit(self.path).path == '/api/control':
                run=payload.get('run','')
                if not isinstance(run,str) or not NAME.fullmatch(run) or not (RUNS/run/'result.json').is_file():
                    raise ValueError('Choose a completed video analysis')
                if payload.get('acknowledge_synthetic_geometry') is not True:
                    raise ValueError('Acknowledge the synthetic through-only geometry before starting')
                from src.video_demand import export_demand
                import tempfile
                with tempfile.TemporaryDirectory() as temp:
                    export_demand(json.loads((RUNS/run/'result.json').read_text()),Path(temp),payload.get('assume_unobserved_zero') is True)
                if not LOCK.acquire(blocking=False):
                    self.json(409,{'error':'An analysis is already running'}); return
                write_json(RUNS/run/'control-status.json',dict(state='processing',message='Starting connected control…'))
                threading.Thread(target=control_job,args=(run,payload.get('assume_unobserved_zero') is True,RUNS),daemon=True).start()
                self.json(202,{'run':run}); return
            if urlsplit(self.path).path == '/api/benchmark':
                run = payload.get('run', '')
                if not isinstance(run, str) or not NAME.fullmatch(run) or not (RUNS / run / 'result.json').is_file():
                    raise ValueError('Choose an existing analysis')
                result = json.loads((RUNS / run / 'result.json').read_text())
                if not result.get('profile', {}).get('gates'):
                    raise ValueError('Add road zones and counting lines and rerun YOLO11 before a traffic-demand benchmark')
                if payload.get('assume_unobserved_zero') is not True:
                    raise ValueError('Explicit acknowledgement of replay assumptions required')
                if (RUNS / run / 'sumo').exists():
                    raise ValueError('This benchmark already exists. Open its report or create a new analysis.')
                if not LOCK.acquire(blocking=False):
                    self.json(409, {'error': 'An analysis is already running'}); return
                write_json(RUNS / run / 'sumo-status.json', dict(state='processing', message='Starting SUMO…'))
                threading.Thread(target=benchmark_job, args=(run,RUNS), daemon=True).start()
                self.json(202, {'run': run}); return
            if urlsplit(self.path).path != '/api/analyse':
                self.json(404, {'error': 'Unknown endpoint'}); return
            sources = json.loads((ROOT / 'vision/sources.json').read_text())
            upload = payload.get('upload')
            if upload is not None and (not isinstance(upload, str) or not NAME.fullmatch(upload)
                    or not (uploads(RUNS) / upload / 'metadata.json').is_file()):
                raise ValueError('Attach a valid video first')
            if (not upload and payload.get('source') not in sources) or not isinstance(payload.get('profile'), dict):
                raise ValueError('Choose a catalog source and profile')
            if upload and payload['profile'].get('source_id') != upload:
                raise ValueError('The scene profile must belong to this uploaded video')
            if upload and not payload['profile'].get('observed_arms'):
                payload['profile']['measurement_mode'] = 'detection_only'
            seconds = payload.get('max_seconds')
            if seconds is not None and (isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 2 <= seconds <= 600):
                raise ValueError('max_seconds must be between 2 and 600')
            # Validate before launching; no arbitrary paths, commands or URLs accepted.
            import tempfile
            with tempfile.TemporaryDirectory() as temp:
                check = Path(temp) / 'profile.json'
                write_json(check, payload['profile']); load_profile(check)
            if payload.get('run_control'):
                if payload.get('acknowledge_synthetic_geometry') is not True:
                    raise ValueError('Acknowledge synthetic geometry for the connected experiment')
                if not payload['profile'].get('gates'):
                    raise ValueError('Connected control needs counting lines; configure zones and lines first')
                if set(payload['profile']['observed_arms']) != set('NSEW') and payload.get('assume_unobserved_zero') is not True:
                    raise ValueError('Partial coverage requires the explicit zero-demand assumption')
            if not LOCK.acquire(blocking=False):
                self.json(409, {'error': 'An analysis is already running'}); return
            run = 'analysis-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
            threading.Thread(target=job, args=(run, payload,RUNS), daemon=True).start()
            self.json(202, {'run': run})
        except OSError as exc:
            self.json(507 if exc.errno == 28 else 500, {'error': 'Not enough disk space. Free storage and retry.' if exc.errno == 28 else str(exc)})
        except (ValueError, KeyError, TypeError) as exc:
            self.json(400, {'error': str(exc)})

    def end_headers(self):
        if getattr(self,'_workspace_cookie',None):self.send_header('Set-Cookie',self._workspace_cookie)
        if hosted():self.send_header('Cache-Control','private, no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        super().end_headers()


def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--port', type=int, default=int(os.environ.get('PORT','8790'))); p.add_argument('--host',default='0.0.0.0' if hosted() else '127.0.0.1')
    a = p.parse_args(); RUNS.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer((a.host, a.port), Handler) as server:
        print(f'Vision Studio: http://{a.host}:{a.port}/', flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass


if __name__ == '__main__':
    main()
