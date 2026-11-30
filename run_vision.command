#!/bin/zsh
set -eu
cd -- "${0:A:h}"
if [[ -x .venv/bin/python ]] && .venv/bin/python -c 'import json,urllib.request; assert json.load(urllib.request.urlopen("http://127.0.0.1:8790/api/health",timeout=2))["app"]=="intersection-vision-studio"' 2>/dev/null; then
  print 'Vision Studio is already running. Open http://127.0.0.1:8790/'
  exit 0
fi
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
fi
if ! command -v ffmpeg >/dev/null 2>&1; then
  print 'FFmpeg is required. On macOS: brew install ffmpeg'
  exit 1
fi
.venv/bin/python -m pip install -r requirements-vision.txt -r requirements-sumo.txt
if [[ ! -f artifacts/vision/aerial-yolo11/result.json ]]; then
  output="artifacts/vision/aerial-$(date +%Y%m%d-%H%M%S)"
  .venv/bin/python -u -m src.vision --source aerial --profile vision/aerial.json --sample-fps 5 --out "$output"
fi
print '\nOpen http://127.0.0.1:8790/ in your browser. Stop with Ctrl+C.\n'
exec .venv/bin/python -u vision_studio.py --port 8790
