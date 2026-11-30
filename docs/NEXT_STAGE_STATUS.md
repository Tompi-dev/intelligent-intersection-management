# Next-stage status - 30 November 2026

The roadmap screenshot requested board restart (28 November 2026), SUMO with field geometry/video counts plus Webster and actuated baselines (20 December 2026), and longest-queue/H2 smoothing/hysteresis with a 10% waiting reduction target (31 January 2027).

## Numbering and actual owners

| Actual task | Scope | Owner | Deadline / acceptance status |
|---|---|---|---|
| IIM-15 | Historical October publication | Tomiris | Kept unchanged; not reused |
| IIM-16 | Board restart and access (roadmap's IIM-15) | Tomiris / admin | Original target 28 Nov, recorded 30 Nov; supervisor acceptance and GitHub access pending |
| IIM-17 | Field geometry and permissioned video arrival counts | Aida / aidakentay666 | 20 Dec 2026; no field dataset supplied yet |
| IIM-18 | SUMO/TraCI and baseline experiment | Tomiris / admin | 20 Dec 2026; synthetic implementation executed, full field acceptance pending |
| IIM-19 | Longest-queue + H2 and evaluation | Tomiris / admin; independent evaluation/review Aisana / Kuanyshbek | 31 Jan 2027; implementation exercised, full experiment/review pending |
| IIM-20 | Independent H2 review and held-out paired evaluation | Aisana / Kuanyshbek | 31 Jan 2027; assigned, actual review and experiment pending |

Existing student accounts remain assigned to the IIM project. On 30 November an authorized system invitation was sent to the supervisor and a custom `IIM Supervisor Viewer` role was assigned **only to IIM**, allowing basic project, issue, issue-comment, article and article-comment reading. No edit/admin privileges were granted. Invitation acceptance and receipt were not confirmed. No substantive supervisor message or feedback is claimed. Repository access requires the supervisor's GitHub account and a separate invitation; YouTrack access does not provide GitHub access.

## Implemented

The optional SUMO 1.28.0 environment is isolated in `.venv`. The experiment builds a single-lane through-only junction with netconvert, validates interval arrival counts, generates the same exact routes for each seed/policy, runs TraCI, audits applied green/yellow/all-red states, and exports source/input hashes and metrics. Four policies are compared. H2 shares the original controller's guards, adds a time-based EWMA and retains hysteresis. Repeated timestamps do not overweight one sample; recovery after a long observation gap resets the filter. Missing/stale data retain fixed fallback.

## Scope still requiring work

- Select and validate real geometry and current movement rules; the documented Astana candidate is not a measured field model.
- Obtain video use permission, independent interval arrival counts, annotations and separate calibration/evaluation periods. No fake interviews, counts or feedback are used.
- Expand the phase/conflict model for any actual turn lanes and pedestrians before calling it a real-site model.
- Run the complete evaluation plan, including held-out demand cases, at least 10 paired seeds per case, realistic sensing/failure conditions and latency. Record actual review by another student.
- The bounded Webster reference currently uses the entire supplied demand for descriptive replay. Freeze it on separate development demand before claiming held-out effectiveness.
- The 10% reduction is a research target. Synthetic smoke-test gains do not establish it; report native actuated even when it beats H2.

No previous submission tag is moved. This development branch is based on the October submission branch, whose PR is still open; the new changes require peer review too.
