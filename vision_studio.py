"""Local Vision Studio: video analysis jobs, calibrated profiles and evidence."""
import argparse
import json
import mimetypes
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone
from urllib.parse import urlsplit, parse_qs, unquote
from src.vision import ROOT, fetch_source, load_profile, process, write_json

RUNS = ROOT / 'artifacts/vision'
WEB = ROOT / 'vision-web'
LOCK = threading.Lock()
NAME = re.compile(r'^[a-zA-Z0-9_-]{1,100}$')


def benchmark_job(run):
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
        LOCK.release()


def job(run, payload):
    out = RUNS / run
    try:
        video, source = fetch_source(payload['source'])
        profile_path = RUNS / (run + '-profile.json')
        write_json(profile_path, payload['profile'])
        load_profile(profile_path)
        process(video, profile_path, out, source, sample_fps=5 if payload['source']=='aerial' else 10,
                device='cpu', max_seconds=payload.get('max_seconds') or source.get('default_max_seconds'))
    except Exception as exc:
        out.mkdir(parents=True, exist_ok=True)
        write_json(out / 'status.json', dict(state='error', message=str(exc), progress=0))
    finally:
        LOCK.release()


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
        if url.path == '/api/health':
            self.json(200, dict(app='intersection-vision-studio', version=1, busy=LOCK.locked()))
        elif url.path == '/api/catalog':
            runs = []
            for p in sorted(RUNS.glob('*/result.json'), key=lambda p: p.stat().st_mtime, reverse=True):
                data = json.loads(p.read_text())
                runs.append(dict(id=p.parent.name, title=data['source']['title'],
                    summary=data['summary'], source_id=data['profile'].get('source_id')))
            self.json(200, dict(runs=runs, sources=json.loads((ROOT / 'vision/sources.json').read_text()),
                profiles={p.stem: json.loads(p.read_text()) for p in (ROOT / 'vision').glob('*.json')
                          if p.name != 'sources.json'}, busy=LOCK.locked()))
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
        elif url.path == '/api/status':
            name = parse_qs(url.query).get('run', [''])[0]
            if not NAME.fullmatch(name):
                self.json(400, {'error': 'Invalid run'}); return
            p = RUNS / name / 'status.json'
            self.json(200, json.loads(p.read_text()) if p.exists() else dict(state='downloading', progress=0, message='Downloading source video'))
        elif url.path.startswith('/runs/'):
            parts = unquote(url.path).split('/')
            if len(parts) < 4 or not NAME.fullmatch(parts[2]):
                self.send_error(404); return
            folder = (RUNS / parts[2]).resolve()
            path = folder.joinpath(*parts[3:]).resolve()
            if not path.is_relative_to(folder) or not path.is_file() or path.suffix not in {'.json', '.csv', '.mp4', '.jpg', '.html'}:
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
        origin = self.headers.get('Origin')
        if self.headers.get('Host') not in hosts or (origin and urlsplit(origin).netloc not in hosts):
            self.json(403, {'error': 'Use the local studio origin'}); return
        try:
            length = int(self.headers.get('Content-Length', 0))
            if not 0 < length < 100_000 or self.headers.get_content_type() != 'application/json':
                raise ValueError('A small JSON request is required')
            payload = json.loads(self.rfile.read(length))
            if urlsplit(self.path).path == '/api/benchmark':
                run = payload.get('run', '')
                if not isinstance(run, str) or not NAME.fullmatch(run) or not (RUNS / run / 'result.json').is_file():
                    raise ValueError('Choose an existing analysis')
                if payload.get('assume_unobserved_zero') is not True:
                    raise ValueError('Explicit acknowledgement of replay assumptions required')
                if (RUNS / run / 'sumo').exists():
                    raise ValueError('This benchmark already exists. Open its report or create a new analysis.')
                if not LOCK.acquire(blocking=False):
                    self.json(409, {'error': 'An analysis is already running'}); return
                write_json(RUNS / run / 'sumo-status.json', dict(state='processing', message='Starting SUMO…'))
                threading.Thread(target=benchmark_job, args=(run,), daemon=True).start()
                self.json(202, {'run': run}); return
            if urlsplit(self.path).path != '/api/analyse':
                self.json(404, {'error': 'Unknown endpoint'}); return
            sources = json.loads((ROOT / 'vision/sources.json').read_text())
            if payload.get('source') not in sources or not isinstance(payload.get('profile'), dict):
                raise ValueError('Choose a catalog source and profile')
            seconds = payload.get('max_seconds')
            if seconds is not None and (isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 2 <= seconds <= 600):
                raise ValueError('max_seconds must be between 2 and 600')
            # Validate before launching; no arbitrary paths, commands or URLs accepted.
            import tempfile
            with tempfile.TemporaryDirectory() as temp:
                check = Path(temp) / 'profile.json'
                write_json(check, payload['profile']); load_profile(check)
            if not LOCK.acquire(blocking=False):
                self.json(409, {'error': 'An analysis is already running'}); return
            run = 'analysis-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
            threading.Thread(target=job, args=(run, payload), daemon=True).start()
            self.json(202, {'run': run})
        except (ValueError, KeyError, TypeError) as exc:
            self.json(400, {'error': str(exc)})

    def end_headers(self):
        self.send_header('X-Content-Type-Options', 'nosniff')
        super().end_headers()


def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--port', type=int, default=8790)
    a = p.parse_args(); RUNS.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer(('127.0.0.1', a.port), Handler) as server:
        print(f'Vision Studio: http://127.0.0.1:{a.port}/', flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass


if __name__ == '__main__':
    main()
