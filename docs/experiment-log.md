# Experiment log

Measured results only. Hardware: Intel i7-13700H (20 threads), Linux, CPython 3.13.9,
h3-py 4.5.1, Shapely 2.2.0, pyproj 3.8.0.

## 2026-12-06 — slice 1 (synthetic fixtures only)

**Arc–chord deviation of H3 edges vs planar lon/lat**: see table in
[decisions.md](decisions.md) D4 (great-circle midpoint vs chord, lat 55–82, lon −10–35).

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

## 2026-12-06 — slice 4: Download API (Brannstasjoner) and Atom (Naturvernområder)

**Acquisition**: Brannstasjoner national GML (43.5 KB zip) → 638 points, 638 cells (res 8),
≈ 0.5 s live. Naturvernområder Trøndelag GPKG (4.8 MB zip) → 417 MultiPolygons, 4 intersect
the pilot bbox (413 skipped as outside scope), 52 cells (res 8), ≈ 1.2 s live, 0 repairs.
Full index of all four curated datasets (`gss index --strict`): 22.9 s wall time, all succeeded.

**Reference evaluation** (same seed/generator; queries in the pilot bbox; Brannstasjoner with
`--query-bbox 10.2 63.35 10.6 63.48` because its scope is `full`):

| dataset | res | query size | TP | FP | FN | TN | precision | recall |
|---|---|---|---|---|---|---|---|---|
| Brannstasjoner (points) | 8 | ~200 m | 0 | 2 | 0 | 198 | 0.0 | null |
| | 8 | ~2 km | 9 | 13 | 0 | 178 | 0.409 | 1.0 |
| | 8 | ~10 km | 120 | 20 | 0 | 60 | 0.857 | 1.0 |
| | 9 | ~200 m | 0 | 1 | 0 | 199 | 0.0 | null |
| | 9 | ~2 km | 9 | 5 | 0 | 186 | 0.643 | 1.0 |
| | 9 | ~10 km | 120 | 7 | 0 | 73 | 0.945 | 1.0 |
| Naturvernområder (polygons) | 8 | ~200 m | 7 | 9 | 0 | 184 | 0.438 | 1.0 |
| | 8 | ~2 km | 22 | 12 | 0 | 166 | 0.647 | 1.0 |
| | 8 | ~10 km | 112 | 17 | 0 | 71 | 0.868 | 1.0 |
| | 9 | ~200 m | 7 | 2 | 0 | 191 | 0.778 | 1.0 |
| | 9 | ~2 km | 22 | 4 | 0 | 174 | 0.846 | 1.0 |
| | 9 | ~10 km | 112 | 10 | 0 | 78 | 0.918 | 1.0 |

Index sizes: Brannstasjoner 638 cells at both resolutions (one station per cell);
Naturvernområder 52 (res 8) / 249 (res 9). Across all four datasets, 2 resolutions and 3
query sizes (7 200 queries), no false negatives were observed. With few positives (e.g. 7–9
TP for small queries) precision estimates are uncertain.

## 2026-12-06 — slice 4b: Turrutebasen national file; lookup fix

**Acquisition/index** (Download API national GML, res 8): 175 791 features (171 980 lines,
9 811 points) → 100 004 cells; `gss index` wall 129 s (cover 96 s), peak RSS 1.56 GB; SQLite
store with all four datasets 5.1 MB. Res 9: 311 158 cells (15 MB single-dataset store),
build + publish 125 s.

**Lookup query plan** (D18): one query cell against the 100k-cell snapshot: 6.85 ms with
`JOIN` (full occupancy scan), 0.02 ms with `CROSS JOIN` (primary-key probe). End-to-end
`search()` on the four-dataset store, warm median of 10, after the fix:

| query | query cells | candidates | latency |
|---|---|---|---|
| ~200 m site | 1 | 2 | 1.2 ms (7.9 ms before fix) |
| 0.08° × 0.04° | 54 | 4 | 2.3 ms (9.3 ms) |
| 0.5° × 0.25° | 1 574 | 4 | 23.9 ms (31.1 ms) |
| 2° × 1° | 23 956 | 4 | 362.6 ms (347.3 ms) |

The largest query is dominated by computing the query cover, not the lookup.

**Reference evaluation, Turrutebasen national** (seed 20261206, 200 queries per class):

| query area | res | query size | TP | FP | FN | TN | precision | recall |
|---|---|---|---|---|---|---|---|---|
| pilot bbox | 8 | ~200 m | 19 | 52 | 0 | 129 | 0.268 | 1.0 |
| | 8 | ~2 km | 145 | 29 | 0 | 26 | 0.833 | 1.0 |
| | 8 | ~10 km | 192 | 6 | 0 | 2 | 0.970 | 1.0 |
| | 9 | ~200 m | 19 | 25 | 0 | 156 | 0.432 | 1.0 |
| | 9 | ~2 km | 145 | 18 | 0 | 37 | 0.890 | 1.0 |
| | 9 | ~10 km | 192 | 4 | 0 | 4 | 0.980 | 1.0 |
| Trøndelag [8.5, 62.5, 12.5, 64.5] | 8 | ~200 m | 9 | 36 | 0 | 155 | 0.200 | 1.0 |
| | 8 | ~2 km | 52 | 16 | 0 | 132 | 0.765 | 1.0 |
| | 8 | ~10 km | 125 | 7 | 0 | 68 | 0.947 | 1.0 |

The pilot-bbox counts are identical to the WFS run (slice 3), consistent with both
distributions holding the same features there. The res-8 pilot run started before the
lookup fix, so its latencies (6.8–10.2 ms median) are not comparable; the other runs used
the fixed plan. Results in `experiments/results/` and `experiments/results/trondelag/`.

## 2026-12-06 — hierarchical display (H3 id ranges)

`viewport_occupancy` on the four-dataset store (median of 5, in-process):

| view | display res | view cells | non-empty | latency |
|---|---|---|---|---|
| mainland Norway [4, 57.8, 31.5, 71.3] | 4 | 1 622 | 381 | 50 ms |
| mainland Norway | 5 | 10 976 | 1 994 | 90 ms |
| Trøndelag [8.5, 62.5, 12.5, 64.5] | 6 | 2 031 | 1 068 | 14 ms |
| Trondheim region | 7 | 738 | 348 | 4 ms |
| Trondheim | 8 (index) | 225 | 169 | 2 ms |

Range scans: ~0.01 ms per parent (res 5–7), counts identical to a `cell_to_parent` rollup.
H3 cell area at lat ~63°: res 8 ≈ 0.47 km² (global average 0.74 km²).

## 2026-12-06 — representative polygons and consolidated results

`experiments/eval_representative.py`: 8 fixed named polygons (3 site ~150 × 100 m, 3 local
~1.5 km, 2 larger ~10 km) × 4 datasets, res 8 and 9 built from one acquisition (wall 278 s,
peak RSS 1.76 GB). 0 false negatives; precision site 0.33 / 0.33, local 0.75 / 1.00, larger
1.00 / 1.00, all 0.79 / 0.88 (res 8 / 9). Full tables in [results.md](results.md), which is
now generated from the JSON results by `experiments/summarize.py`.

## 2026-12-06 — reproducibility check from a clean copy

Copied all tracked + untracked-not-ignored files (excluding `experiments/results/`) to an
empty directory and followed the README literally: `uv sync --locked`; `uv run pytest`
(102 passed); fixture regeneration byte-identical; synthetic index + search; real index of all
four datasets with `--strict` (all succeeded, wall 147 s, peak RSS 1.56 GB, Turrutebasen
175 791 features → 100 004 cells); real search identical to the working tree;
`pytest -m live` (4 passed); frontend `npm ci`, `npm test` (11 passed), `npm run build`,
`npm run lint` clean; API + Vite dev server, browser search and cell click with no console
errors. Port 8000 was occupied on this machine, so the API ran on 8765 with
`GSS_API=http://127.0.0.1:8765` as documented in `frontend/README.md`.

## 2026-12-06 — Docker Compose verification

`docker build --target test .`: 103 passed. `docker compose up --build`: api healthy, web up on
:8080; through nginx: `/api/health` ok, `/api/docs` → `/api/openapi.json` (servers `/api`),
`POST /api/search` with `examples/query_trondheim.geojson` gives the same candidates as the
local run (Grunnvannsborehull 39, Turrutebasen 24, Brannstasjoner 1, Naturvernområder 1),
`/api/cells?…&resolution=6` ok, invalid query → 422. In the API container: uid 10001, writes to
`/app` and `/app/data` fail (read-only filesystem), `sha256sum -c` OK. Browser at :8080: search,
cell click and res-6 overview work, no console errors. Issues found and fixed during setup:
uv cache in the image layer (878 → 507 MB), `COPY --chmod=0444` making the new data
directory non-traversable, and the `/api` prefix (see D21).
