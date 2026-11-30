"""YOLO11/ByteTrack video measurements; no roadside signal actuation.

All coordinates are normalized image coordinates. Queue values are explicitly
pixel-motion proxies; unknown approaches remain None. Model imports are lazy
so counting logic and the rest of the project can run without torch installed.
"""
from __future__ import annotations
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
ARMS = ('N', 'S', 'E', 'W')
VEHICLES = {2: 'car', 3: 'motorcycle', 5: 'bus', 7: 'truck'}


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf8')
    temporary.replace(path)


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def load_profile(path):
    p = json.loads(Path(path).read_text())
    observed = p['observed_arms']
    if not observed or len(set(observed)) != len(observed) or set(observed) - set(ARMS):
        raise ValueError('observed_arms must contain unique N/S/E/W labels')
    def point(v):
        return len(v) == 2 and all(isinstance(n, (float, int)) and not isinstance(n, bool)
                                and math.isfinite(n) and 0 <= n <= 1 for n in v)
    for z in p['zones']:
        if z['arm'] not in observed or len(z['polygon']) < 3 or not all(map(point, z['polygon'])):
            raise ValueError('Invalid polygon or unobserved arm')
    if {z['arm'] for z in p['zones']} != set(observed):
        raise ValueError('Each observed approach needs a queue polygon')
    names = set()
    for g in p['gates']:
        if (g['name'] in names or not point(g['a']) or not point(g['b']) or g['a'] == g['b']
                or g['positive_arm'] not in observed or g['negative_arm'] not in observed
                or g['positive_arm'] == g['negative_arm']):
            raise ValueError('Invalid counting line')
        names.add(g['name'])
    for key in ('stationary_norm_s', 'stationary_dwell_s', 'line_deadband', 'bin_s'):
        if not isinstance(p[key], (int, float)) or not math.isfinite(p[key]) or p[key] <= 0:
            raise ValueError(key + ' must be positive and finite')
    return p


def inside(point, polygon):
    x, y = point
    result = False
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            result = not result
    return result


def line_side(point, gate, deadband):
    ax, ay = gate['a']; bx, by = gate['b']
    distance = ((bx - ax) * (point[1] - ay) - (by - ay) * (point[0] - ax)) / math.hypot(bx - ax, by - ay)
    return 1 if distance > deadband else -1 if distance < -deadband else 0


def crosses_segment(old, new, gate):
    """Intersection must land on the finite gate, not its infinite extension."""
    a, b = gate['a'], gate['b']
    ux, uy = new[0] - old[0], new[1] - old[1]
    vx, vy = b[0] - a[0], b[1] - a[1]
    denominator = ux * vy - uy * vx
    if abs(denominator) < 1e-12:
        return False
    wx, wy = a[0] - old[0], a[1] - old[1]
    t = (wx * vy - wy * vx) / denominator
    s = (wx * uy - wy * ux) / denominator
    return 0 <= t <= 1 and 0 <= s <= 1


class Measurements:
    def __init__(self, profile):
        self.p = profile
        self.tracks = {}
        self.sides = {}
        self.counted = set()
        self.events = []
        self.unique = set()
        self.classes = Counter()

    def step(self, now, detections):
        queues = {arm: 0 if arm in self.p['observed_arms'] else None for arm in ARMS}
        for d in detections:
            track = d['id']
            if track is None:
                continue
            if track not in self.unique:
                self.unique.add(track); self.classes[d['class']] += 1
            box = d['box']
            anchor = ((box[0] + box[2]) / 2, box[3])
            previous = self.tracks.get(track)
            still_since = None
            if previous and 0 < now - previous['time'] <= 1:
                speed = math.dist(anchor, previous['point']) / (now - previous['time'])
                if speed <= self.p['stationary_norm_s']:
                    still_since = previous['still_since'] if previous['still_since'] is not None else previous['time']
            stopped = still_since is not None and now - still_since >= self.p['stationary_dwell_s']
            matches = [z['arm'] for z in self.p['zones'] if inside(anchor, z['polygon'])]
            if stopped and len(set(matches)) == 1:
                queues[matches[0]] += 1
            d['stopped'] = stopped
            for gate in self.p['gates']:
                key = (track, gate['name'])
                side = line_side(anchor, gate, self.p['line_deadband'])
                old = self.sides.get(key)
                if side:
                    if (old and side != old['side'] and key not in self.counted
                            and now - old['time'] <= 1.5
                            and crosses_segment(old['point'], anchor, gate)):
                        arm = gate['positive_arm'] if side > 0 else gate['negative_arm']
                        self.events.append(dict(time_s=round(now, 3), arm=arm, track_id=track,
                                                vehicle_class=d['class'], gate=gate['name']))
                        self.counted.add(key)
                    self.sides[key] = dict(side=side, point=anchor, time=now)
            self.tracks[track] = dict(point=anchor, time=now, still_since=still_since)
        self.tracks = {k: v for k, v in self.tracks.items() if now - v['time'] <= 5}
        self.sides = {k: v for k, v in self.sides.items() if now - v['time'] <= 5}
        return queues


def fetch_source(source_id):
    catalog = json.loads((ROOT / 'vision/sources.json').read_text())
    source = catalog[source_id]
    folder = ROOT / 'artifacts/cv-source'; folder.mkdir(parents=True, exist_ok=True)
    dest = folder / source['filename']
    if not dest.exists():
        request = urllib.request.Request(source['url'], headers={'User-Agent': 'IntersectionLabStudentResearch/1.0'})
        temporary = dest.with_suffix('.download')
        with urllib.request.urlopen(request, timeout=90) as response, temporary.open('wb') as out:
            while chunk := response.read(1024 * 1024):
                out.write(chunk)
        temporary.replace(dest)
    return dest, source


def export_counts(folder, events, duration, profile, source):
    rows = []
    start = 0.0
    while start < duration:
        end = min(duration, start + profile['bin_s'])
        for arm in profile['observed_arms']:
            rows.append(dict(start_s=start, end_s=end, arm=arm,
                count=sum(e['arm'] == arm and start <= e['time_s'] < end for e in events),
                source=source['page'] + '; YOLO11 count-line throughput, unvalidated'))
        start = end
    with (folder / 'counts.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['start_s', 'end_s', 'arm', 'count', 'source'])
        writer.writeheader(); writer.writerows(rows)


def process(video, profile_path, out, source, *, sample_fps=10, max_seconds=None,
            device='cpu', model_path='models/yolo11n.pt', progress=None):
    import cv2
    import torch
    from ultralytics import YOLO
    from src.controller import SmoothedController
    profile = load_profile(profile_path)
    if not 1 <= sample_fps <= 30:
        raise ValueError('sample_fps must be between 1 and 30')
    if max_seconds is not None and (not math.isfinite(max_seconds) or max_seconds <= 0):
        raise ValueError('max_seconds must be positive and finite')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    status = lambda **kw: write_json(out / 'status.json', kw)
    status(state='processing', progress=0, message='Normalizing video timestamps; loading YOLO11n + ByteTrack')
    started = time.monotonic()
    cap = None
    try:
        preview = out / 'video.mp4'
        # Some WebM files advertise a 30000 fps timebase to OpenCV. Normalize
        # timestamps with FFmpeg before sampling; retain the original hash.
        command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(Path(video).resolve())]
        if max_seconds:
            command += ['-t', str(max_seconds)]
        command += ['-an', '-vf', 'scale=960:-2', '-r', '30', '-c:v', 'libx264',
                    '-preset', 'fast', '-crf', '24', '-movflags', '+faststart', str(preview)]
        with (out / 'encode.log').open('w') as encode_log:
            subprocess.run(command, stdout=subprocess.DEVNULL, stderr=encode_log, check=True)
        cap = cv2.VideoCapture(str(preview))
        fps = cap.get(cv2.CAP_PROP_FPS)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or not math.isfinite(fps) or fps <= 0 or total <= 0:
            raise ValueError('Cannot decode video or read its duration')
        limit = total
        stride = max(1, round(fps / sample_fps))
        duration = limit / fps
        weights = ROOT / model_path
        weights.parent.mkdir(parents=True, exist_ok=True)
        # Official Ultralytics weights only. No cloud API or video upload.
        if not weights.exists():
            downloaded = YOLO('yolo11n.pt')
            import shutil
            shutil.move(str(downloaded.ckpt_path), weights)
        model = YOLO(str(weights))
        measurements = Measurements(profile)
        controller = SmoothedController()
        frames = []
        cpu_times = []
        number = 0
        while number < limit:
            ok, frame = cap.read()
            if not ok:
                raise RuntimeError('Video ended before the declared frame count')
            if number % stride:
                number += 1; continue
            now = number / fps
            t0 = time.monotonic()
            r = model.track(frame, persist=True, tracker='bytetrack.yaml', classes=list(VEHICLES),
                            conf=0.20, iou=0.5, imgsz=640, device=device, verbose=False)[0]
            cpu_times.append((time.monotonic() - t0) * 1000)
            h, w = frame.shape[:2]
            boxes = r.boxes
            ids = boxes.id.int().cpu().tolist() if boxes.id is not None else [None] * len(boxes)
            detections = [dict(id=track, box=[round(x / (w if i % 2 == 0 else h), 5) for i, x in enumerate(box)],
                               confidence=round(conf, 3), **{'class': VEHICLES[int(cls)]})
                for box, track, conf, cls in zip(boxes.xyxy.cpu().tolist(), ids,
                    boxes.conf.cpu().tolist(), boxes.cls.cpu().tolist())]
            queues = measurements.step(now, detections)
            # Partial coverage cannot silently become four empty approaches.
            observation = dict(timestamp_s=now, queues=queues) if all(v is not None for v in queues.values()) else None
            decision = controller.tick(now, observation)
            frames.append(dict(time_s=round(now, 4), detections=detections, queues=queues,
                               cumulative=len(measurements.events), decision=decision))
            if len(frames) == 1:
                cv2.imwrite(str(out / 'poster.jpg'), frame)
            if len(frames) % 20 == 0:
                status(state='processing', progress=round(number / limit, 3),
                       frames=len(frames), message=f'Tracking frame {number}/{limit}')
                print(f'{number}/{limit} frames; {len(measurements.events)} crossings', flush=True)
            number += 1
        cap.release()
        export_counts(out, measurements.events, duration, profile, source)
        git = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True)
        result = dict(schema_version=1, source=source, profile=profile, duration_s=duration,
            source_fps=fps, processed_fps=fps / stride, frames=frames, events=measurements.events,
            summary=dict(unique_tracks=len(measurements.unique), crossings=len(measurements.events),
                by_class=dict(measurements.classes), by_arm=dict(Counter(e['arm'] for e in measurements.events)),
                mean_inference_ms=round(sum(cpu_times) / len(cpu_times), 2),
                elapsed_s=round(time.monotonic() - started, 2)),
            manifest=dict(model='YOLO11n COCO-pretrained', tracker='ByteTrack', device=device,
                torch_version=torch.__version__, video_sha256=sha(video), model_sha256=sha(weights),
                profile_sha256=sha(profile_path), pipeline_sha256=sha(__file__), source_commit=git.stdout.strip(),
                model_license='Ultralytics AGPL-3.0 / Enterprise',
                working_tree_dirty=bool(subprocess.run(['git', 'status', '--porcelain'], cwd=ROOT, capture_output=True, text=True).stdout.strip()),
                video_changes='Resized to 960px, normalized to 30 fps; audio removed; detections displayed as separate overlay',
                accuracy_validated=False, geometry_validated=False,
                count_semantics='Cross-section passages; not calibrated upstream arrival demand',
                queue_semantics='Stopped tracks in polygons using normalized pixel motion, no metric calibration',
                unknown_arms=[a for a in ARMS if a not in profile['observed_arms']]))
        write_json(out / 'result.json', result)
        with (out / 'events.csv').open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=['time_s', 'arm', 'track_id', 'vehicle_class', 'gate'])
            writer.writeheader(); writer.writerows(measurements.events)
        status(state='complete', progress=1, frames=len(frames), message='Analysis complete')
        return result
    except Exception as exc:
        status(state='error', progress=0, message=str(exc))
        raise
    finally:
        if cap is not None:
            cap.release()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', default='montreal', choices=['montreal', 'san-francisco'])
    p.add_argument('--profile', type=Path, default=ROOT / 'vision/montreal.json')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--device', default='cpu')
    p.add_argument('--sample-fps', type=float, default=10)
    p.add_argument('--max-seconds', type=float)
    p.add_argument('--video', type=Path, help='Optional local video; provide --source-info and a calibrated --profile')
    p.add_argument('--source-info', type=Path, help='JSON with title, author, page, license and license_url for local video')
    a = p.parse_args()
    if a.video:
        if not a.source_info:
            p.error('--video requires --source-info; never infer ownership or license')
        video, source = a.video, json.loads(a.source_info.read_text())
        if any(not isinstance(source.get(k), str) or not source[k].strip()
               for k in ('title', 'author', 'page', 'license', 'license_url')):
            p.error('Source metadata needs title, author, page, license and license_url')
    else:
        video, source = fetch_source(a.source)
    result = process(video, a.profile, a.out, source, device=a.device,
                     sample_fps=a.sample_fps, max_seconds=a.max_seconds)
    print(json.dumps(result['summary'], indent=2))


if __name__ == '__main__':
    main()
