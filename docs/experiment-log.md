# Experiment log

Measured results only. Hardware: Intel i7-13700H (20 threads), Linux, CPython 3.13.9,
h3-py 4.5.1, Shapely 2.2.0, pyproj 3.8.0.

## 2026-12-06 — slice 1 (synthetic fixtures only)

**Arc–chord deviation of H3 edges vs planar lon/lat**: see table in
[decicions.md](decicions.md) D4 (great-circle midpoint vs chord, lat 55–82, lon −10–35).

**H3 `overlap` mode vs planar intersection reference** (res 8, 300 random triangles,
sizes 0.0005–0.01°, lat 58–70): 0 missing, 0 extra cells.

**Test suite**: `uv run pytest` → 60 passed (≈3 s). Mutation checks (manual, reverted):
* removing the 1-cell candidate ring → 2 cover tests fail;
* ε = 1e-12 → ε-bound tests (4) and boundary-point tests (2) fail.

**Synthetic index** (config/synthetic_datasets.yaml, res 8): points 22 features → 21 cells;
lines 2 → 36; polygons 2 → 108; empty 0 → 0; lat/lon points 1 → 1; missing source → failed.
SQLite file 36 KB. Build time < 15 ms per dataset.

**Query latency** (in-process `search()`, warm median of 20 after 1 cold run, 6-dataset store):

| query | query cells | candidates | warm median |
|---|---|---|---|
| 0.005° × 0.0025° (site) | 2 | 2 | 1.1 ms |
| 0.08° × 0.04° (local) | 54 | 2 | 2.1 ms |
| 0.5° × 0.25° (larger) | 1574 | 4 | 22.6 ms |

Latency is dominated by computing the query cover (Shapely per-cell polygons), not the
SQLite lookup. Not representative of real data volumes; no precision/recall evaluation
yet (requires real acquired features).
