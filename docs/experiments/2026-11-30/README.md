# Executed SUMO fixture experiment - 30 November 2026

Source commit: `60a4ed83bd3c617a47905a962d1c1bb5869702e7`. Both manifests report a clean working tree. The results below are synthetic smoke evidence, not field effectiveness.

33 automated unit/API/experiment tests passed. The final audited code was executed in 24 SUMO 1.28.0 runs: 4 policies, 3 paired seeds, 2 sensing conditions. Each run served all 312 measurement-cohort vehicles; none remained unfinished. Applied TLS logs contained zero conflicting signals, overlong greens or skipped clearance stages.

| Policy | Ideal queues: mean wait (s) | Noisy queues: mean wait (s) |
|---|---:|---:|
| webster | 26.77 | 26.77 |
| actuated | 7.14 | 7.14 |
| longest_queue | 15.74 | 17.72 |
| smoothed_hysteresis | 8.74 | 8.85 |

Noise: independent uniform integer error +/-3 vehicles on each approach, applied to the adaptive policies only. Native actuated retains its built-in detectors. Waiting is 1-second stopped-time accounting plus origin insertion delay for all vehicles scheduled after the 60-second warm-up, with a drain cap. Cohort arrivals occur until 540 s; all vehicles finish before the cap.

H2 reduced mean waiting relative to raw longest-queue on this fixture, but native actuated performed better than H2. Do not omit that baseline. Bootstrap intervals in the JSON files use only three paired seeds and are exploratory.

The bounded Webster plan uses average demand across the full provided fixture and clamps green times; it is not a separately calibrated field plan. Geometry and arrival counts are explicitly synthetic. No video detector, camera-based queue estimate, real intersection model or measured real-world congestion reduction is claimed. `target_established` remains false for every policy.

## Reproduce

```sh
.venv/bin/python -m src.sumo_experiment --seeds 1 2 3 --out artifacts/reproduce-clean
.venv/bin/python -m src.sumo_experiment --seeds 1 2 3 --queue-noise 3 --out artifacts/reproduce-noisy
```

Input and source hashes, exact parameters, seed lists and version are in each manifest. Per-run metric records are consolidated in metrics.json. Local full evidence additionally contains identical seeded routes, input files, netconvert network, programme definitions, decisions.csv and tripinfo.xml.

Tasks: https://tomiris.youtrack.cloud/issue/IIM-18 and https://tomiris.youtrack.cloud/issue/IIM-19 . Acceptance and limitations: ../../NEXT_STAGE_STATUS.md .
