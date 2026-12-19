# Intersection Vision Studio

Diploma research prototype: video measurements, guarded traffic simulation, visible vehicle damage, severity estimates, plate OCR and preliminary inspection reports.

## Run

This branch is a self-contained hosting bundle, built from an explicit public-file allowlist. It includes the trained weights and three recorded demonstrations. Desktop uploads, generated private reports and training images are excluded.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-vision.txt -r requirements-sumo.txt
python vision_studio.py --port 8790
```

FFmpeg and Git must also be available. Open `http://127.0.0.1:8790/`. Docker installs system dependencies and uses CPU-only Torch:

```sh
docker build -f Dockerfile.render -t intersection-vision .
docker run --rm -p 8080:10000 -e IIM_PUBLIC_ORIGIN=http://localhost:8080 intersection-vision
```

Open `http://localhost:8080/`. An HTTPS deployment must set `IIM_PUBLIC_ORIGIN` to its actual origin. Render injects `PORT`; the application binds to `0.0.0.0` in hosted mode. Health endpoint: `/api/health`.

## What works

- Attach a video and run YOLO11n COCO / YOLO11n-OBB DOTA with automatic model selection and ByteTrack. Road zones and counting lines are configured once per camera for directional counts. Unobserved directions remain unknown.
- Replay video passage events as identical SUMO demand. Compare native Webster and actuated control against guarded longest-queue and smoothed H2 controllers through SUMO-RL. This is a deterministic comparison, not a trained RL policy.
- Vehicle damage: vehicle tracks, specialist damage proposals, conditional Light / Medium / Severe predictions, and Unknown when evidence is insufficient. Play the annotated result.
- Number plates: YOLOv9-t plate detector and CCT-XS OCR through FastALPR. Repeated reads are aggregated; automatic text remains unverified. Unreadable plates remain unknown.
- Create per-vehicle Word/PDF reports plus summary Word/PDF/CSV and ZIP. Kazakhstan rules are a reference checked on 19 December 2026. Predictions do not establish a legal violation, prescribe mandatory replacement or issue fines.

## Hosting limits

Hosted mode allows uploads up to 50 MB and analysis of the first 15 seconds. One model job runs at a time across the service. Each browser has a separate opaque-cookie workspace with a 350 MB storage allowance. Workspaces expire after six hours of inactivity and may disappear on a restart or deployment; download reports you need to keep. Public demo MP4s are shared read-only files; result metadata, new uploads and reports are separated.

There are no accounts, permanent database, background queue or service-level availability guarantee in this version. The Render deployment uses the Free compute plan, a Torch-free ONNX FP32 runtime and the existing trained YOLO11 weights. Free services sleep when idle and temporary uploads disappear on sleep/restart. Build and memory-test evidence is recorded separately from model accuracy metrics.

## Evidence and limitations

- Damage detector, held-out test: mAP50 0.1155; operating-point precision 0.2290, recall 0.1352. It misses defects and produces false proposals. No validated healthy-negative video cohort.
- Severity classifier, held-out still images: accuracy 66.80%, macro-F1 about 0.669. These figures do not measure road-video accuracy.
- Public damage clips show stationary damaged cars with camera movement. They do not demonstrate damaged vehicles driving past a fixed camera.
- Plate OCR has not been independently validated on Kazakhstan plates. The damaged-car demo can have no readable plate.
- SUMO geometry is synthetic and through-only. CV line passages are not validated upstream arrivals. A 10% waiting-time reduction has not been established. No roadside traffic-light hardware is controlled.
- Winter/summer tyres, fog lights and windshield condition do not have trained, validated specialist models in this release.

The UI's Technical evidence section exposes model provenance and allowlisted scripts. Model metadata and public media licences are retained. `third_party/README.md` and the accompanying notices credit upstream methods; Ultralytics code/weights are AGPL-3.0 / Enterprise, while datasets and videos have separate licences.

## Verification

```sh
python -m unittest discover -s tests -q
node --test tests/traffic_control.test.cjs
```

The full local suite passed 142 tests before preparing this bundle. A hosted-mode test on the packaged files uploaded a public clip, ran actual damage/severity/OCR inference, downloaded Word/PDF/CSV/ZIP exports and checked that another visitor could not access those uploads, results or exports. The packaged application was checked locally. Live Render deployment is verified separately; resource measurements are in deployment/render-runtime-check.json.
