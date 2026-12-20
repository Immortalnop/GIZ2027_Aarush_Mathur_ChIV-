# Load test: notes approved at the same time

## Default: limit 5/1, up to 5 s waiting in place

`python scripts/load_test.py --n 20 --limit 5/1` · rule-based adapter (measures the system around the model, not GPU speed) · real HTTP mock with Dynamics-style 429 + Retry-After

| Measure | Value |
|---|---|
| notes at once | 20 |
| secrets planted | 17 |
| mock limit (requests/s) | 5/1 |
| 429 answers from the mock | 30 |
| approved and delivered at once | 20 |
| approved, queued (delivered later) | 0 |
| delivered after the queue worker | 20 |
| missing reports | 0 |
| duplicate reports | 0 |
| failed jobs | 0 |
| secrets leaked into any file | 0 |
| approval latency p50 / p95 / max (s) | 2.04 / 3.62 / 3.62 |
| all approvals done after (s) | 3.6 |
| queue drained after (s) | 0.0 |

Result: **passed**: every report arrived exactly once, nothing leaked.

## Harsher: limit 2/1, at most 1 s waiting in place (`--limit 2/1 --inline-wait 1`)

| Measure | Value |
|---|---|
| notes at once | 20 |
| secrets planted | 17 |
| mock limit (requests/s) | 2/1 |
| 429 answers from the mock | 41 |
| approved and delivered at once | 4 |
| approved, queued (delivered later) | 16 |
| delivered after the queue worker | 20 |
| missing reports | 0 |
| duplicate reports | 0 |
| failed jobs | 0 |
| secrets leaked into any file | 0 |
| approval latency p50 / p95 / max (s) | 1.51 / 1.52 / 1.56 |
| all approvals done after (s) | 1.6 |
| queue drained after (s) | 9.3 |

Result: **passed**: every report arrived exactly once, nothing leaked.
