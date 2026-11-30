#!/bin/zsh
set -eu
cd -- "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  print 'Create the environment and install requirements-sumo.txt first. See docs/SUMO_RUN_RU.md.'
  exit 1
fi
exec .venv/bin/python -m src.sumo_experiment "$@"
