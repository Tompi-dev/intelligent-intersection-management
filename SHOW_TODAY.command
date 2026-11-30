#!/bin/zsh
set -eu
cd -- "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  print 'First install the simulation environment: see docs/SUMO_RUN_RU.md.'
  exit 1
fi
if [[ ! -f artifacts/meeting-ready/replay.html ]]; then
  .venv/bin/python -u meeting_demo.py --out artifacts/meeting-ready
fi
exec open artifacts/meeting-ready/replay.html
