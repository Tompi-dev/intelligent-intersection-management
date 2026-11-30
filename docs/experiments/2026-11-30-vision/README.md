# Video inference and SUMO evidence — 30 November 2026

This folder records executed local experiments, not fabricated ground truth. See `summary.json` for source attribution, exact model/input/profile hashes and source commits. Full videos and per-frame outputs remain in ignored local `artifacts/vision/` directories. Reproduction and demonstration: [../../VISION_STUDIO_RU.md](../../VISION_STUDIO_RU.md).

| Source | Processed duration | Frames | Model | Distinct track IDs | Estimated counted crossings |
|---|---:|---:|---|---:|---:|
| Taryn Elliott aerial excerpt / Pexels | 18 s | 90 | YOLO11n-OBB DOTAv1 | 102 | 20 (N 10, S 8, E 1, W 1) |
| Thomas1313 / Montréal / Wikimedia | 60.6 s | 606 | YOLO11n COCO | 91 | 22 (E 14, W 8) |
| Editor / San Francisco / Wikimedia | 35 s | 350 | YOLO11n COCO | 103 | 3 (E 2, W 1) |

Track IDs are not guaranteed unique physical vehicles. The San Francisco clip is an occlusion/close-up stress example, not an intersection demand measurement. Montréal labels are logical camera-relative movements; the line measures passages inside the scene. The aerial excerpt uses four one-way upstream boundaries, image-relative N/S/E/W labels and SIFT/RANSAC reference registration. The final aerial run has zero registration failures, all configured zones/lines in frame for every processed sample, and adaptive H2 preview stages NS green → yellow → all-red → EW green. These conditions do not establish detector/count accuracy.

## Paired simulation replay

Every policy receives the same seeded generated arrival schedule within each seed. Each source comparison has 4 policies × 3 seeds (12 evaluation runs), plus 4 separate seed-1 FCD recordings for the animated replay. Both comparisons completed with zero unfinished vehicles and zero audited transition violations.

| Video-derived counts | Webster | SUMO actuated | Longest queue | H2 |
|---|---:|---:|---:|---:|
| Aerial | 3.08 s | 2.88 s | 10.30 s | 4.83 s |
| Montréal | 1.06 s | 7.26 s | 4.03 s | 1.39 s |

Values are mean cohort waiting across three seeds, including insertion delay, under the existing synthetic through-only geometry and ideal SUMO queue observations. Initial filmed queues are not imported. Montréal's unseen N/S approaches are explicitly assumed empty for this illustrative replay. Short counts are redistributed within bins by the seeded route generator. Webster uses the same supplied period for descriptive calibration; no independent calibration/test split is claimed. The aerial period implies an oversaturated critical-flow estimate, so the bounded Webster reference uses its maximum cycle. None of these results establishes a real-site 10% improvement; H2 does not beat Webster in these two short scenarios.

## Verification

55 automated tests passed, including counting direction/de-duplication, finite-segment boundaries, stopped-track dwell, missing-approach handling, camera-coordinate projection, video byte-range delivery, origin/path checks and a real SUMO regression for the first maximum-length native green. Dependency checks, Python compilation and JavaScript syntax checks passed. The SUMO logger now records native signals after their simulation step, matching their applied/FCD timestamp.

The final aerial inference records clean source commit `85f70300becccc318bf97d31c95664c3431533fa`. Corrected SUMO experiments record their own source commit and source hashes. Browser visual interaction verification was blocked by a saved local-origin permission; no successful browser click/playback test is claimed. The separately exported annotated video was generated from actual stored detections and inspected as an image frame.

## Sources

- Aerial: https://www.pexels.com/video/traffic-on-an-intersection-road-in-a-city-3121459/ — Taryn Elliott, Pexels License, https://www.pexels.com/license/ . Excerpt/resizing/frame normalization/audio removal and model overlays are adaptations.
- Montréal: https://commons.wikimedia.org/wiki/File:Intersection_Pie-IX-Sherbrooke.webm — Thomas1313, CC BY-SA 4.0, https://creativecommons.org/licenses/by-sa/4.0/ . Derived footage retains this license.
- San Francisco: https://commons.wikimedia.org/wiki/File:Street_traffic.webm — Editor, CC BY 3.0, https://creativecommons.org/licenses/by/3.0/ . Credit and modifications retained.
- Models: https://docs.ultralytics.com/models/yolo11/ and https://docs.ultralytics.com/tasks/obb/ . Ultralytics AGPL-3.0 / Enterprise; DOTA provenance/academic-use terms are documented in the guide.
