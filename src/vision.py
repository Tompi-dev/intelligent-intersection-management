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
    if (not observed and p.get('measurement_mode') != 'detection_only') or len(set(observed)) != len(observed) or set(observed) - set(ARMS):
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
        directions = [g.get('positive_arm'), g.get('negative_arm')]
        if (g['name'] in names or not point(g['a']) or not point(g['b']) or g['a'] == g['b']
                or any(a is not None and a not in observed for a in directions)
                or not any(directions) or directions[0] == directions[1]):
            raise ValueError('Invalid counting line')
        names.add(g['name'])
    for key in ('stationary_norm_s', 'stationary_dwell_s', 'line_deadband', 'bin_s'):
        if not isinstance(p[key], (int, float)) or not math.isfinite(p[key]) or p[key] <= 0:
            raise ValueError(key + ' must be positive and finite')
    if p.get('model','yolo11n.pt') not in ('auto','yolo11n.pt','yolo11n-obb.pt'):
        raise ValueError('Only official YOLO11n detection/OBB weights are supported')
    size = p.get('inference_imgsz', 640)
    if isinstance(size, bool) or not isinstance(size, int) or not 320 <= size <= 1280 or size % 32:
        raise ValueError('inference_imgsz must be a multiple of 32 between 320 and 1280')
    if p.get('processing_width',960) not in (960,1920):
        raise ValueError('processing_width must be 960 or 1920')
    crop_arms=set()
    for crop in p.get('approach_crops',[]):
        rect=crop['rect']
        if (crop['arm'] not in observed or crop['arm'] in crop_arms or len(rect)!=4
                or not point(rect[:2]) or not point(rect[2:]) or rect[0]>=rect[2] or rect[1]>=rect[3]):
            raise ValueError('Invalid or repeated approach crop')
        crop_arms.add(crop['arm'])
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


def project(point, matrix):
    x, y = point
    den = matrix[2][0]*x + matrix[2][1]*y + matrix[2][2]
    if abs(den) < 1e-10:
        raise ValueError('Invalid scene projection')
    return [(matrix[0][0]*x+matrix[0][1]*y+matrix[0][2])/den,
            (matrix[1][0]*x+matrix[1][1]*y+matrix[1][2])/den]


class SceneRegistration:
    """SIFT/RANSAC reference registration for a moving/zooming camera.

    This compensates image motion, not metric perspective or road elevation.
    A failed match invalidates measurements instead of assuming an empty road.
    """
    def __init__(self, reference):
        import cv2
        self.cv = cv2
        self.features = cv2.SIFT_create(nfeatures=1200)
        self.keypoints, self.descriptors = self.features.detectAndCompute(reference, None)
        self.matcher = cv2.BFMatcher(cv2.NORM_L2)
        self.h, self.w = reference.shape[:2]

    def match(self, image):
        import numpy as np
        kp, descriptors = self.features.detectAndCompute(image, None)
        if descriptors is None or self.descriptors is None:
            return None, None
        pairs = self.matcher.knnMatch(self.descriptors, descriptors, k=2)
        good = [a for pair in pairs if len(pair)==2 for a,b in [pair] if a.distance < .7*b.distance]
        if len(good) < 12:
            return None, None
        src = np.float32([self.keypoints[m.queryIdx].pt for m in good]).reshape(-1,1,2)
        dst = np.float32([kp[m.trainIdx].pt for m in good]).reshape(-1,1,2)
        h, mask = self.cv.findHomography(src, dst, self.cv.RANSAC, 3)
        if h is None or mask.sum()<10 or mask.mean()<.3 or not np.isfinite(h).all():
            return None, None
        d = np.diag([self.w,self.h,1])
        normalized = np.linalg.inv(d) @ h @ d
        if not .2 < abs(np.linalg.det(normalized[:2,:2])) < 8:
            return None, None
        return normalized.tolist(), np.linalg.inv(normalized).tolist()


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
            anchor = d.get('reference_anchor', ((box[0] + box[2]) / 2, box[3]))
            previous = self.tracks.get(track)
            still_since = None
            if previous and 0 < now - previous['time'] <= 1:
                speed = math.dist(anchor, previous['point']) / (now - previous['time'])
                if speed <= self.p['stationary_norm_s']:
                    still_since = previous['still_since'] if previous['still_since'] is not None else previous['time']
            stopped = still_since is not None and now - still_since >= self.p['stationary_dwell_s']
            matches = [z['arm'] for z in self.p['zones'] if inside(anchor, z['polygon']) and (not d.get('approach') or z['arm']==d['approach'])]
            if stopped and len(set(matches)) == 1:
                queues[matches[0]] += 1
            d['stopped'] = stopped
            for gate in self.p['gates']:
                if d.get('approach') and d['approach'] not in (gate['positive_arm'],gate['negative_arm']):continue
                key = (track, gate['name'])
                side = line_side(anchor, gate, self.p['line_deadband'])
                old = self.sides.get(key)
                if side:
                    if (old and side != old['side'] and key not in self.counted
                            and now - old['time'] <= 1.5
                            and crosses_segment(old['point'], anchor, gate)):
                        arm = gate['positive_arm'] if side > 0 else gate['negative_arm']
                        if arm is not None:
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
                source=source['page'] + '; YOLO11 ' + profile.get('count_semantics', 'count-line throughput') + ', unvalidated'))
        start = end
    with (folder / 'counts.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['start_s', 'end_s', 'arm', 'count', 'source'])
        writer.writeheader(); writer.writerows(rows)


def model_weights(name):
    import shutil
    weights = ROOT / 'models' / name
    weights.parent.mkdir(parents=True, exist_ok=True)
    if not weights.exists():
        from src.inference_backend import lightweight
        if lightweight():raise ValueError('Required pinned model weights are not installed')
        from ultralytics import YOLO
        downloaded = YOLO(name)
        shutil.move(str(downloaded.ckpt_path), weights)
    return weights


def select_video_model(video, device='cpu'):
    """Compare vehicle detection evidence; this is a heuristic, not camera calibration."""
    import cv2
    from src.inference_backend import yolo_class,video_capture
    YOLO=yolo_class()
    cap = video_capture(video)
    samples = []
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        for fraction in (0, .4, .8):
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(total * fraction)))
            ok, frame = cap.read()
            if ok:
                samples.append(frame)
    finally:
        cap.release()
    if not samples:
        raise ValueError('Cannot decode frames for automatic model selection')
    scores = {}
    for name, classes in [('yolo11n.pt', list(VEHICLES)), ('yolo11n-obb.pt', [9, 10])]:
        detector = YOLO(str(model_weights(name)))
        predictions = detector.predict(samples, classes=classes, conf=.20, imgsz=640, device=device, verbose=False)
        confidences = []
        for prediction in predictions:
            boxes = prediction.obb if prediction.obb is not None else prediction.boxes
            confidences.extend(boxes.conf.cpu().tolist())
        scores[name] = dict(detections=len(confidences), score=round(sum(c*c for c in confidences), 5))
    chosen = max(scores, key=lambda name: scores[name]['score'])
    return chosen, dict(method='Vehicle-confidence comparison on three sampled frames; heuristic, not accuracy validation',
                        selected=chosen, samples=len(samples), candidates=scores,
                        no_vehicles=all(v['detections']==0 for v in scores.values()))


def process(video, profile_path, out, source, *, sample_fps=10, max_seconds=None,
            device='cpu'):
    import cv2
    from src.inference_backend import yolo_class,configure_threads,runtime_info,lightweight,ffmpeg_threads,video_capture
    YOLO=yolo_class();configure_threads()
    from src.controller import SmoothedController
    profile = load_profile(profile_path)
    if lightweight():
        profile['inference_imgsz']=640;profile['processing_width']=960
        profile['runtime_note']='ONNX FP32 at 640px; original calibrated coordinates remain normalized'
    if not 1 <= sample_fps <= 30:
        raise ValueError('sample_fps must be between 1 and 30')
    if max_seconds is not None and (not math.isfinite(max_seconds) or max_seconds <= 0):
        raise ValueError('max_seconds must be positive and finite')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    status = lambda **kw: write_json(out / 'status.json', kw)
    status(state='processing', progress=0, message='Normalizing video timestamps; loading YOLO11n + ByteTrack')
    started = time.monotonic()
    pipeline_source = Path(__file__).read_text()
    pipeline_hash = hashlib.sha256(pipeline_source.encode()).hexdigest()
    (out / 'pipeline-source.py').write_text(pipeline_source)
    cap = None
    try:
        preview = out / 'video.mp4'
        # Some WebM files advertise a 30000 fps timebase to OpenCV. Normalize
        # timestamps with FFmpeg before sampling; retain the original hash.
        command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *ffmpeg_threads(), '-i', str(Path(video).resolve())]
        if max_seconds:
            command += ['-t', str(max_seconds)]
        command += ['-an', '-vf', f"scale={profile.get('processing_width',960)}:-2", '-r', '30', '-c:v', 'libx264',
                    '-preset', 'fast', '-crf', '24', '-movflags', '+faststart', *ffmpeg_threads(), str(preview)]
        with (out / 'encode.log').open('w') as encode_log:
            subprocess.run(command, stdout=subprocess.DEVNULL, stderr=encode_log, check=True)
        cap = video_capture(preview)
        fps = cap.get(cv2.CAP_PROP_FPS)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or not math.isfinite(fps) or fps <= 0 or total <= 0:
            raise ValueError('Cannot decode video or read its duration')
        limit = total
        stride = max(1, round(fps / sample_fps))
        duration = limit / fps
        selection = None
        if profile.get('model') == 'auto':
            status(state='processing', progress=0, message='Comparing street and aerial YOLO11 models on sample frames…')
            selected, selection = select_video_model(preview, device)
            profile['model'] = selected
            write_json(profile_path, profile)
        weights = model_weights(profile.get('model','yolo11n.pt'))
        class_names = {9:'large vehicle',10:'small vehicle'} if '-obb' in weights.name else VEHICLES
        model = YOLO(str(weights))
        crop_models = {crop['arm']: YOLO(str(weights)) for crop in profile.get('approach_crops', [])}
        measurements = Measurements(profile)
        controller = SmoothedController()
        frames = []
        cpu_times = []
        number = 0
        registration = None
        while number < limit:
            ok, frame = cap.read()
            if not ok:
                raise RuntimeError('Video ended before the declared frame count')
            if number % stride:
                number += 1; continue
            now = number / fps
            transform = [[1,0,0],[0,1,0],[0,0,1]]
            inverse = transform
            if profile.get('register_camera'):
                if registration is None:
                    registration = SceneRegistration(frame)
                else:
                    transform, inverse = registration.match(frame)
            t0 = time.monotonic()
            h, w = frame.shape[:2]
            detections = []
            regions = profile.get('approach_crops') or [dict(arm=None,rect=[0,0,1,1])]
            for region_number, region in enumerate(regions):
                x0,y0,x1,y1=region['rect']
                corners = [[x0,y0],[x1,y0],[x1,y1],[x0,y1]]
                if region['arm'] and transform is not None:
                    corners=[project(p,transform) for p in corners]
                left=max(0,int(min(p[0] for p in corners)*w));right=min(w,int(max(p[0] for p in corners)*w))
                top=max(0,int(min(p[1] for p in corners)*h));bottom=min(h,int(max(p[1] for p in corners)*h))
                if right-left<32 or bottom-top<32:continue
                detector=crop_models.get(region['arm'],model)
                r=detector.track(frame[top:bottom,left:right],persist=True,tracker='bytetrack.yaml',classes=list(class_names),
                    conf=0.20,iou=0.5,imgsz=profile.get('inference_imgsz',640),device=device,verbose=False)[0]
                boxes=r.obb if r.obb is not None else r.boxes
                ids=boxes.id.int().cpu().tolist() if boxes.id is not None else [None]*len(boxes)
                for detection_index,(box,track,conf,cls) in enumerate(zip(boxes.xyxy.cpu().tolist(),ids,boxes.conf.cpu().tolist(),boxes.cls.cpu().tolist())):
                    global_box=[(box[i]+(left if i%2==0 else top))/(w if i%2==0 else h) for i in range(4)]
                    detections.append(dict(id=(track+region_number*100000) if track is not None else None,
                        box=[round(v,5) for v in global_box],confidence=round(conf,3),
                        **{'class':class_names[int(cls)]},approach=region['arm']))
                    if r.obb is not None:
                        corners=r.obb.xyxyxyxy[detection_index].cpu().tolist()
                        detections[-1]['polygon']=[[round((x+left)/w,5),round((y+top)/h,5)] for x,y in corners]
            cpu_times.append((time.monotonic() - t0) * 1000)
            if inverse is not None:
                for d in detections:
                    box = d['box']
                    # Aerial profiles use box centres, road-level profiles use feet.
                    anchor = [(box[0]+box[2])/2, (box[1]+box[3])/2 if profile.get('anchor')=='centre' else box[3]]
                    d['reference_anchor'] = project(anchor, inverse)
                queues = measurements.step(now, detections)
            else:
                queues = {a: None for a in ARMS}
            if transform is not None:
                for zone in profile['zones']:
                    projected = [project(p, transform) for p in zone['polygon']]
                    if not all(0 <= x <= 1 and 0 <= y <= 1 for x,y in projected):
                        queues[zone['arm']] = None
                for gate in profile['gates']:
                    if not all(0 <= x <= 1 and 0 <= y <= 1 for x,y in [project(gate['a'],transform),project(gate['b'],transform)]):
                        for arm in (gate['positive_arm'],gate['negative_arm']):
                            if arm is not None: queues[arm] = None
            # Partial coverage cannot silently become four empty approaches.
            observation = dict(timestamp_s=now, queues=queues) if all(v is not None for v in queues.values()) else None
            decision = controller.tick(now, observation)
            frames.append(dict(time_s=round(now, 4), detections=detections, queues=queues,
                               cumulative=len(measurements.events), decision=decision,
                               scene_transform=transform))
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
            manifest=dict(model='YOLO11n-OBB DOTAv1-pretrained' if '-obb' in weights.name else 'YOLO11n COCO-pretrained', tracker='ByteTrack', device=device,
                torch_version=runtime_info()['version'] if not lightweight() else None,
                inference_backend=runtime_info(), video_sha256=sha(video), model_sha256=sha(weights),
                exported_model=getattr(model,'record',None),
                profile_sha256=sha(profile_path), pipeline_sha256=pipeline_hash, source_commit=git.stdout.strip(),
                model_license='Ultralytics AGPL-3.0 / Enterprise',
                model_selection=selection,
                working_tree_dirty=bool(subprocess.run(['git', 'status', '--porcelain'], cwd=ROOT, capture_output=True, text=True).stdout.strip()),
                video_changes=f"Resized to {profile.get('processing_width',960)}px, normalized to 30 fps; audio removed; detections displayed as separate overlay",
                accuracy_validated=False, geometry_validated=False,
                count_semantics=profile.get('count_semantics', 'Cross-section passages; not calibrated upstream arrival demand'),
                camera_registration='SIFT/RANSAC reference image, no metric calibration' if profile.get('register_camera') else 'None; static-camera assumption',
                track_scope='Independent approach crop trackers with namespaced IDs' if crop_models else 'Full-frame tracker',
                registration_failures=sum(f['scene_transform'] is None for f in frames),
                incomplete_coverage_arms=[a for a in ARMS if any(f['queues'][a] is None for f in frames)],
                queue_semantics='Stopped tracks in polygons using normalized pixel motion, no metric calibration',
                unknown_arms=[a for a in ARMS if a not in profile['observed_arms']]))
        write_json(out / 'result.json', result)
        with (out / 'coverage.csv').open('w', newline='') as f:
            writer = csv.writer(f); writer.writerow(['time_s', *ARMS])
            writer.writerows([frame['time_s'], *[int(frame['queues'][a] is not None) for a in ARMS]] for frame in frames)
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
    p.add_argument('--source', default='montreal', choices=['montreal', 'san-francisco', 'aerial'])
    p.add_argument('--profile', type=Path, help='Defaults to the selected source profile')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--device', default='cpu')
    p.add_argument('--sample-fps', type=float, default=10)
    p.add_argument('--max-seconds', type=float)
    p.add_argument('--video', type=Path, help='Optional local video; provide --source-info and a calibrated --profile')
    p.add_argument('--source-info', type=Path, help='JSON with title, author, page, license and license_url for local video')
    a = p.parse_args()
    if a.video:
        if not a.source_info or not a.profile:
            p.error('--video requires --source-info and a calibrated --profile')
        video, source = a.video, json.loads(a.source_info.read_text())
        if any(not isinstance(source.get(k), str) or not source[k].strip()
               for k in ('title', 'author', 'page', 'license', 'license_url')):
            p.error('Source metadata needs title, author, page, license and license_url')
    else:
        video, source = fetch_source(a.source)
    profile_path=a.profile or ROOT/'vision'/(a.source+'.json')
    result = process(video, profile_path, a.out, source, device=a.device,
                     sample_fps=a.sample_fps, max_seconds=a.max_seconds or source.get('default_max_seconds'))
    print(json.dumps(result['summary'], indent=2))


if __name__ == '__main__':
    main()
