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

## 2026-12-06 — slice 2: first real source (Grunnvannsborehull, NGU OGC API Features)

**Acquisition** (pilot bbox [10.2, 63.35, 10.6, 63.48] + 0.001° pad, 8 collections,
page size 1000): 1 467 Point features, per-collection `numberMatched` equal to retrieved
(energibronn 1 284 over 2 pages), 0 null geometries, 0 repairs. Live fetch ≈ 2.5 s.
Server bbox edge check (exact bbox vs 0.05°-padded bbox, all 8 collections): 1 459 inside,
0 missing, 0 returned outside.

**Index**: res 8 → 205 cells (SQLite 53 KB incl. registry of 4); res 9 → 486 cells (61 KB).
Build + publish ≈ 0.035 s.

**Reference evaluation** (`experiments/eval_reference.py`, seed 20261206, 200 queries per
size class, results in `experiments/results/`; each run re-acquired live, both returned
1 467 features):

| res | query size | TP | FP | FN | TN | precision | recall | median query cells | warm median / p95 latency |
|---|---|---|---|---|---|---|---|---|---|
| 8 | ~200 m | 10 | 75 | 0 | 115 | 0.118 | 1.0 | 2 | 1.06 / 1.31 ms |
| 8 | ~2 km | 125 | 48 | 0 | 27 | 0.723 | 1.0 | 11 | 1.44 / 1.67 ms |
| 8 | ~10 km | 195 | 5 | 0 | 0 | 0.975 | 1.0 | 116 | 3.98 / 5.61 ms |
| 9 | ~200 m | 10 | 26 | 0 | 164 | 0.278 | 1.0 | 3 | 1.11 / 1.67 ms |
| 9 | ~2 km | 125 | 30 | 0 | 45 | 0.806 | 1.0 | 48.5 | 2.14 / 3.00 ms |
| 9 | ~10 km | 195 | 3 | 0 | 2 | 0.985 | 1.0 | 674 | 13.11 / 25.03 ms |

Observations: no false negatives (consistent with the conservative cover). False
positives dominate for queries smaller than a cell (res 8 average edge ≈ 0.53 km); res 9
more than doubles site-level precision at 2.4× the cells and ~3× the large-query latency.
Single dataset of points only; lines/polygons not yet evaluated on real data.

## 2026-12-06 — slice 3: lines (Turrutebasen, WFS 2.0 / GML via GDAL)

**Acquisition** (pilot bbox + 0.001° pad, 5 feature types, one unpaged request each,
hits checked before and after): final serving snapshot 675 features (Fotrute 478,
Skiløype 132, Sykkelrute 46, RuteInfoPunkt 19, AnnenRute 0) → 192 cells at res 8.
Live acquisition ≈ 16 s; build + publish ≈ 0.35 s. Source counts changed during the
session (see sources.md, "Instability observed"); an earlier snapshot had 366 features.

**Server bbox edge check**: 674 features intersecting the pilot bbox (from a 0.05°-padded
request), 0 missing from the exact request, 0 returned without intersecting.

**Reference evaluation** (same script, seed and query generator as slice 2; 675 features,
LineString 656 + Point 19; both runs acquired the same 675):

| res | query size | TP | FP | FN | TN | precision | recall | median query cells | warm median latency |
|---|---|---|---|---|---|---|---|---|---|
| 8 | ~200 m | 19 | 52 | 0 | 129 | 0.268 | 1.0 | 2 | 1.01 ms |
| 8 | ~2 km | 145 | 29 | 0 | 26 | 0.833 | 1.0 | 11 | 1.35 ms |
| 8 | ~10 km | 192 | 6 | 0 | 2 | 0.970 | 1.0 | 116 | 3.38 ms |
| 9 | ~200 m | 19 | 25 | 0 | 156 | 0.432 | 1.0 | 3 | 1.12 ms |
| 9 | ~2 km | 145 | 18 | 0 | 37 | 0.890 | 1.0 | 48.5 | 2.15 ms |
| 9 | ~10 km | 192 | 4 | 0 | 4 | 0.980 | 1.0 | 674 | 13.04 ms |

Index: res 8 → 192 cells, res 9 → 650 cells. No false negatives for real lines (the
cover checks cell/line intersection, not vertices). Precision is higher than for the
point dataset at the same query sizes because route lines occupy contiguous cells.
