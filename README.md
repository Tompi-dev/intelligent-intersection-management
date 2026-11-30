# Development of an Intelligent System for Effective Intersection Traffic Management Using Computer Vision Technologies

A diploma project investigating how camera-derived vehicle queues can support constrained adaptive control at one four-arm intersection. The expected outcome is a measured comparison against fixed-time control in simulation, with sensing error and failure handling reported explicitly.

## Problem and users
Fixed timing does not adapt to within-experiment demand variation. Camera estimates can inform decisions but can also be wrong. Intended users are traffic engineers, research operators and academic reviewers. No local congestion finding or measured improvement is claimed yet.

## Team and supervisor
| Member | Profile | Proposed responsibility |
|---|---|---|
| Кентай Аида Бауыржанқызы | https://github.com/akentay | Perception and dataset |
| Касымова Томирис Абзаловна | https://github.com/Tompi-dev | Controller and integration |
| Куанышбек Айсана | https://github.com/Aiisana | Prototype and evaluation |

Supervisor: Туткышбаева Шырын Сарыбаевна. The allocation is proposed for team agreement.

## Scope and development status
One synthetic four-arm junction, through-only NS and EW phases. Deliverables prepared: proposal, 12-paper review, four-system comparison, technology decisions, 16 requirements, architecture, three SVG mockups, constrained controller CLI, a local interactive dashboard connected to the Python controller, and a verification plan. The dashboard supports synthetic queue editing, playback, timing configuration, missing/stale feeds, decision history and JSON export. A separate SUMO/TraCI benchmark now compares bounded Webster, native actuated, raw longest-queue and EWMA/hysteresis policies with paired seeds and exported evidence. The separate YOLO11 Vision Studio now processes licensed real video. Manually validated detection/count accuracy, calibrated field geometry/arrival demand, demonstrated real-site effectiveness, stakeholder interviews and substantive supervisor review remain outstanding.

## Selected and candidate technologies
Executable prototype: Python 3.10+ standard library, JSON fixtures and unittest. The optional simulation environment pins SUMO/TraCI 1.28.0 in `requirements-sumo.txt`. Target integrations still include a detector selected by a YOLO versus RT-DETR benchmark, ByteTrack initially, FastAPI and SQLite. See [decisions](docs/05-technology-decisions.md).

## Links
Project repository: https://github.com/Tompi-dev/intelligent-intersection-management (private). The URLs above identify the individual team accounts.
YouTrack project: https://tomiris.youtrack.cloud/projects/IIM
Kanban board: https://tomiris.youtrack.cloud/agiles/204-1/218-1
Backlog: [14 actual YouTrack issues](docs/tasks/INDEX.md).
Documentation: [index](docs/INDEX.md).
Prototype: [instructions](prototype/README.md).

## Setup run and tests
For the interactive dashboard, use `./run_demo.command` on macOS, then open http://127.0.0.1:8766/. See [demo instructions](DEMO_RU.md). The browser sends synthetic observations to the Python controller through a local API. No third-party packages are required. SVG files remain static design references.

From the repository root, with Python 3.10 or newer installed:

```sh
python3 -m src.controller --input prototype/sample_observations.json
python3 -m unittest discover -s tests -v
```

No third-party package, model download or credentials are needed for the CLI. The sample contains demonstration queues, not camera measurements. Output is a stream of constrained signal states; it is not a traffic simulation or evidence of an efficiency gain.

## Structure
`src/` controller and local API; `web/` interactive HTML/CSS/JavaScript dashboard; `docs/` academic and management material; `diagrams/` editable sources and exports; `prototype/` mockups and JSON demonstration; `tests/` controller and API contract checks; `config/` example timing; `.github/` review and CI configuration.

## SUMO experiments (IIM-18 / IIM-19 + H2)

For the supervisor meeting: [Tomiris's 5–7 minute Russian demonstration guide](docs/MEETING_TODAY_RU.md). On this Mac double-click `SHOW_TODAY.command` to open the prepared animation. On a fresh setup it first runs four seed-1 experiments and records actual SUMO FCD positions and applied TraCI signals. The animation is an offline replay, not a live camera feed or a live browser controller.

See [Russian step-by-step instructions](docs/SUMO_RUN_RU.md). Python 3.10+:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-sumo.txt
.venv/bin/python -m src.sumo_experiment --seeds 1 2 3 --out artifacts/run-01
```

Open `artifacts/run-01/report.html`. Optional sensor-error injection: add `--queue-noise 3` and choose another output directory. Each run records identical routes per seed, manifests/input hashes, physical signal audit, cohort waiting including unfinished vehicles and insertion delay, queues and throughput. Default geometry and arrival counts are **synthetic**; simulator halting counts are not CV estimates. A measured gain on this fixture does not establish the diploma's field target. Native actuated is a separate baseline and can outperform our policy. The old web monitor remains a manual-input demonstration; the simulation runner and its report are separate.

Next-stage tasks: [IIM-16 board/access restart](https://tomiris.youtrack.cloud/issue/IIM-16), [IIM-17 field-data prerequisites](https://tomiris.youtrack.cloud/issue/IIM-17), [IIM-18 SUMO](https://tomiris.youtrack.cloud/issue/IIM-18), [IIM-19 controller/H2](https://tomiris.youtrack.cloud/issue/IIM-19). Historical IIM-15 publication and submission tags are preserved. [Restart status and acceptance](docs/NEXT_STAGE_STATUS.md).

## Contributing and submission
Use [CONTRIBUTING.md](CONTRIBUTING.md), real YouTrack IDs, reviewed branches and progressive individual commits. See [open items](OPEN_ITEMS.md) and [submission template](docs/submission.md). Never fabricate prior contributions or reviews.

## Pre-defense 1 submission

[Stage summary, new report and presentation](docs/submissions/pre-defense-1/README.md). Stage snapshot: `pre-defense-1`. Earlier files in `deliverables/` are historical drafts; current user-supplied submission documents are in `docs/submissions/pre-defense-1/`.


## YOLO11 Vision Studio (30 November 2026)

Run `./run_vision.command`, then open http://127.0.0.1:8790/. Full setup, demonstration script, source attribution and limitations: [docs/VISION_STUDIO_RU.md](docs/VISION_STUDIO_RU.md).

The separate Vision Studio performs actual YOLO11n COCO / YOLO11n-OBB aerial inference and ByteTrack tracking on credited Wikimedia/Pexels footage. It exports finite-line passage counts, timestamped events, stopped-track image-motion proxies and input/model hashes. Scene polygons and lines are editable. Unobserved approaches remain unknown; incomplete observations trigger the Python controller's fallback. An explicit-assumption adapter replays video passage counts in the existing synthetic SUMO geometry with four policies and three paired seeds. This is not surveyed geometry, validated upstream arrival demand, manual detector validation or demonstrated real-intersection effectiveness. The older October dashboard remains a separate manual-input demonstration.
