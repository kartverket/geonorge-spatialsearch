# Decisions, assumptions and limitations

Format: decision, reason, evidence, status. "Measured" means it was observed in this
repository; "assumed" means it has not been verified. Entries record AI-assisted
design work (implemented with an AI coding assistant, reviewed via tests).

## D1 Stack (proposed defaults adopted)
Python 3.13 (existing uv project), h3-py 4.5.1 (H3 C 4.5.0), Shapely 2.2.0, pyproj 3.8.0,
FastAPI 0.165.2, SQLite (stdlib). Exact pins in `pyproject.toml`; `h3` is pinned because the
cover relies on `h3shape_to_cells_experimental`, which has no API stability guarantee.
No GDAL/pyogrio yet: slice 1 reads GeoJSON only. Add when a source requires it.

## D2 Index scheme and resolution
H3, one fixed resolution per store (default 8, configurable). The store records scheme,
resolution, method version and ε in `index_meta` and rejects any other policy
(`IndexMismatchError`). Supported resolutions: 7–10 (see D4). S2 not evaluated.

## D3 Cell relation (the core correctness decision)
* Lines, polygons, query polygons: cell C is selected iff the planar lon/lat polygon of C's
  boundary vertices is within ε of the geometry (`shapely.dwithin`, closed sets → boundary
  contact counts). Holes are respected; multi-part geometries are unioned.
* Points: `h3.latlng_to_cell` (H3's deterministic assignment), as AGENTS.md requires.
* Source geometries and queries are both interpreted with straight edges in lon/lat
  (planar), the GeoJSON convention. Geodesic edges are not modelled.

Why one explicit relation: if a source feature S and query Q share a point x, x lies in
some planar cell polygon C (adjacent planar cell polygons share vertices and tile the
plane), so C is in both covers → no false negative by construction (relies on neighbouring cells sharing identical vertex coordinates; observed for res 8, not proven globally). Measured: covers equal
a brute-force reference for random lines/polygons (tests/test_cells.py).

## D4 Tolerance ε = 1e-5° and why it is needed
H3 cell edges are great-circle arcs, but D3 uses straight lon/lat chords. A point exactly
on a true H3 edge can be assigned by H3 to cell A while lying (planar) just inside B.
Measured max arc–chord deviation (lat 55–82, lon −10–35):

| res | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|
| deviation (deg) | 1.7e-3 | 2.3e-4 | 3.0e-5 | 4.6e-6 | 6.1e-7 | 9.2e-8 | 1.2e-8 |

ε = 1e-5° gives ≥2× margin for res 7–10, so those are the only supported resolutions.
Evidence: with ε≈0 the boundary-point test (query touching a great-circle edge midpoint
from the neighbouring cell) **fails**; with ε=1e-5 it passes. A test asserts the bound.
Cost: cells within ~0.15–1.1 m of a geometry are also selected (extra false positives).

## D5 Candidate generation
Candidates = H3 `overlap` mode (experimental) on the geometry (lines: on an ε-buffer)
+ H3 cell of every vertex, then a 1-cell `grid_disk` ring; every candidate is then
filtered by D3. H3's mode is never the final arbiter. Measured: `overlap` alone agreed
with a planar reference in 300 random small triangles, but removing the ring makes the
hole/multipart and random brute-force tests fail (mutation check), so the ring is required
for ε-cells. Rejected: centre-mode `polygon_to_cells` (misses small/thin polygons;
tested), vertex-only or `grid_path_cells` for lines (misses crossed cells; tested),
bbox filling (not exact occurrence).

## D6 Coordinates and CRS
Internal: WGS84 lon/lat (x=lon). pyproj with `always_xy=True` to `OGC:CRS84`. Sources
declare `crs` and `axis_order`: `xy` (east/north as written, e.g. RFC 7946, OGC API
Features) or `authority` (CRS-defined order, e.g. WFS 2.0 EPSG:4326 lat/lon → swapped
if the CRS's first axis is north/south). Unknown CRS is an error, never assumed WGS84.
Swapped axes are caught by the supported-region check (a Norwegian lat/lon pair read as
lon/lat lands at lon ≥ 55). H3 calls receive (lat, lng) explicitly; JSON uses H3 strings.

## D7 Feature-level failure policy
Null/empty geometries are counted (`features_without_geometry`) and are not errors.
Invalid source geometry is repaired with `make_valid`; each repair and any type change is
logged in snapshot stats. Any feature that cannot be parsed, transformed, is out of
region or has an unsupported type aborts the whole build (nothing silently dropped).
Invalid **query** geometries are rejected, never repaired.

## D8 Storage and lifecycle
SQLite: `datasets` (registry + latest attempt), `snapshots` (scheme, resolution, method,
times, scope, provenance, stats, status), `occupancy(cell_id, snapshot_id)` WITHOUT ROWID
with PK cell-first. Publish = one `BEGIN IMMEDIATE` transaction: insert staging snapshot +
cells → validate row count → delete old occupancy, mark old `superseded`, activate new.
Errors roll back; the previous snapshot stays active and the attempt is recorded as
`failed` separately. Empty successful snapshot (cell_count 0) ≠ no snapshot. Superseded
snapshot metadata is kept for audit; their cells are deleted.

## D9 Eligibility
Only `open` or `synthetic` datasets are indexed; anything else is recorded as `refused`.
The four curated datasets were verified as open (licence, access, UUID, owner) against the
Geonorge catalogue API on 2026-12-06 and set to `open` (record: [sources.md](sources.md)).

## D10 Search semantics
Query cells use the same policy as D3 and the store's resolution. Per dataset:
candidate (≥1 shared cell, any scope), `no_cell_match` (0 shared and query within the
indexed scope), `unknown` (ineligible, not indexed, failed without snapshot, or 0 shared
and query partly/fully outside the scope). Scope: `full`, `bbox`, or `unknown`. Ordering:
matching cells desc, UUID asc (extent ordering, not relevance). Limits: vertices and
query cells (pre-check by geodesic area / average cell area, then exact count).

## D11 Acquisition
Local GeoJSON, OGC API Features and WFS 2.0. OGC API Features: explicit collection
allowlist, `rel=next` paging, `numberMatched` must equal retrieved count per collection;
loops, fetch errors, page limits and duplicate IDs across pages are errors (never partial
success); missing `numberMatched` gives a warning. HTTP: stdlib `urllib`, timeouts
(60 s JSON, 120 s XML), wrong `Content-Crs`/content type rejected. No retries.

WFS 2.0: explicit feature-type allowlist; one unpaged GetFeature per type because the
service does not implement result paging; `hits` before == `wfs:member` count == features
read by GDAL == `hits` after, otherwise the extraction fails. GML is read with GDAL
(pyogrio 0.12.1, GDAL 3.11.4) rather than a custom parser; only the WFS envelope
(root attributes, member count) is read with ElementTree. Geometry is requested in an
east/north CRS (EPSG:25833) and treated with `axis_order: authority`; the bbox is sent in
the CRS's authority order. Rejected: GDAL's WFS driver (it would hide paging/count
handling from us); a hand-written GML parser (AGENTS.md).

Geonorge Download API: endpoints from capabilities `_links` by `rel`; the requested
area/projection/format must be in the area code list before ordering; empty `files`,
files that do not become ready (polling the order `self` link), GML member count ≠
features read by GDAL, or a CRS other than the ordered projection are errors. Only national
files with scope `full` in this slice. `.gml` zip members are streamed to fixed file names in
a temporary directory (2 GiB uncompressed limit as zip-bomb guard), never to archive paths;
GDAL and the envelope counter read from that file. Part counts are per GML layer.

Atom: exactly one entry must match the configured category terms; download size must
equal the advertised `length`; exactly one member with the configured suffix; allowlisted
layers only; the GDAL layer feature count must equal the features read; CRS must match.
The GeoPackage is written to a temporary file with a fixed name and read with GDAL.

File products have no independently published feature count, so completeness rests on
the file being the complete product (plus the checks above). Provenance records sha256,
size, ETag and `Last-Modified` of the file.

## D12 Bounded pilot scope
Extraction is bounded to one pilot bbox (Trondheim, lon 10.2–10.6, lat 63.35–63.48)
shared by all datasets. The request bbox is padded by 0.001° to tolerate server-side bbox
transformation (measured unnecessary for NGU, 0 edge misses); the declared scope stays the
exact bbox. Features retrieved by the padding are indexed too (harmless: outside the scope
the search reports `unknown`/scope warnings anyway). Rejected: national extraction (bulk
harvesting; NGU also has out-of-region points that would abort the build).

## D13 Evaluation method
Reference = Shapely STRtree `intersects` on the same normalised features that were
indexed (same extraction object), planar lon/lat, closed sets. Random rectangles and
triangles, rotated, of ~200 m / 2 km / 10 km, uniform inside the scope (seeded). Metrics are
dataset-level per query; precision/recall are `null` for a zero denominator.

## D14 Map client
React 19 + TypeScript + Vite with OpenLayers 10 (proposed default; React requested). Cell
outlines are derived client-side from H3 ids with h3-js 4.5.0, which uses the same H3 C
core (4.5) as the backend; cell ids and vertices were checked to match h3-py for a sample
cell. Outlines are drawn as straight segments in Web Mercator, so they are a display
approximation (the backend relation uses planar lon/lat edges + ε). All GeoJSON passes
through `ol/format/GeoJSON` with dataProjection EPSG:4326 ([lon, lat]) and
featureProjection EPSG:3857. The dev server proxies `/api` to the FastAPI app, so no CORS
configuration is added to the API. Base map: Kartverket `topograatone` tile cache.

## D15 Source stability safeguards
Motivated by the observed Turrutebasen reload (sources.md): a live service can return
internally consistent but partial results. Safeguards: (1) WFS hits are re-checked after
GetFeature; (2) the indexer refuses a refresh in which a collection/feature type that had
features in the active snapshot returns zero (`--allow-part-drops` overrides); per-part
counts are stored in snapshot stats. Not covered: a first import during a reload, and
partial (non-zero) reloads on later refreshes. File-based distributions (Download
API/Atom) are expected to be more stable and are preferred for the remaining datasets.

## D16 File products larger than the scope
When a source only offers products larger than the pilot scope (Naturvernområder:
Trøndelag county file), the extraction is marked `filter_to_scope` and the indexer keeps
features whose normalised lon/lat geometry intersects the scope bbox; the rest are
counted as `features_outside_scope_skipped`, not silently dropped. Intersecting features
are kept whole (their cells outside the scope are indexed too). The containing area
(county) must cover the scope bbox; this is checked by geography, not automatically.
Brannstasjoner and Turrutebasen use national files instead (scope `full`; Turrutebasen by
explicit user choice over a county file, see D17). Rejected:
server-side polygon clipping (`supportsPolygonSelection`), which would cut geometries and
needs e-mail delivery.

## D17 Turrutebasen distribution
Switched from the WFS (not listed in metadata, observed mid-reload) to the Download API
national GML file (listed in metadata, versioned). Options offered: county file filtered to
the pilot bbox (9 MB), national file (74 MB), keep WFS; the user chose the national file.
Cost: 498 MB GML, ~33 s download + read, ~100 s cover computation, 1.56 GB peak RSS, 100 004
cells at res 8. The drop guard only compares snapshots from the same mechanism (part names
differ between WFS and file products).

## D18 Lookup join order
The occupancy table is cell-first (`PRIMARY KEY (cell_id, snapshot_id)`), but with a plain
`JOIN` SQLite planned a full scan of `occupancy` via `occupancy_by_snapshot` (6.9 ms for one
query cell once a 100k-cell snapshot existed). The lookup uses `CROSS JOIN`, which fixes the
join order in SQLite, so each query cell is a primary-key probe (0.02 ms). A test asserts the
query plan.

## D19 Choropleth and cell inspection (map client)
Requested: H3 grid always visible, hue = number of datasets per cell (0..4), green for cells
in the search area, clickable cells. Implementation:
* The browser computes the viewport grid with h3-js `polygonToCellsExperimental`
  (overlapping) and the server `GET /cells` uses h3-py `h3shape_to_cells_experimental`
  ('overlap') on the same clipped bbox; both gave 276 cells for a test box (unit test).
  The server returns only occupied cells; absent cells are treated as 0 only if the
  server's `view_cell_count` equals the client's count, otherwise as "not loaded".
* Hierarchical overview (revised, see D20): the grid is always visible. The client picks the
  finest display resolution between index-4 and index whose cells are ≥ 14 px wide and that
  needs ≤ 20 000 cells; coarser cells aggregate their index-resolution descendants. The
  earlier version hid the grid beyond 20 000 cells, arguing that H3 parents are not exact
  containers; that conflated search semantics with display aggregation and was revised.
* Colour max = registry size (4 now). The count says nothing about datasets whose indexed
  scope does not cover the cell; the legend says so, and the cell panel reports those
  datasets as `unknown`, never as absent.
* Green = cells of the last search's server-side query cover (same policy as search), not a
  client-side approximation; before Search is pressed no cells are green. In the overview,
  a coarse cell is green if any of the query cells descends from it.
* Clicked cell = `latLngToCell` of the click position (H3's own assignment).
* Measured: at lat ~63° res 8 cells average 0.47 km² vs the global 0.74 km²; area/average
  estimates undercounted cells by ~1.6×. Cell-count estimates (viewport and search
  pre-check) now divide by the area of the cell at the centre; the viewport endpoint also
  checks the exact count.

## D20 Hierarchical display via H3 id ranges
H3 ids store the resolution and then one 3-bit digit per level, coarse to fine, so every
resolution-8 descendant of a parent lies in one contiguous id range (remaining digits 0..6,
the rest 7) and no other resolution-8 cell does; 15-character lowercase hex ids sort like
the integers. The cell-first occupancy primary key therefore answers "which datasets occur
in this parent" with one B-tree range scan (`cells.descendant_range`, `Store.lookup_ranges`).
No derived table or extra pipeline step is needed; search never uses it.
* Verified: range membership ⇔ `cell_to_parent` descent for sampled cells, neighbours and
  pentagon parents (unit test); range counts equal an exact `cell_to_parent` rollup on the
  real index (300 parents each at res 5/6/7, 0 mismatches); query plan is
  `SEARCH ... USING PRIMARY KEY (cell_id>? AND cell_id<?)` (test).
* Display resolutions: index-4 .. index (res 4–8). Coarse cells: count = datasets with ≥ 1
  occupied descendant. Cell panel: "occupied" = some descendant occupied (with the number
  of occupied index cells); scope relations use the union of descendant cells (vertex
  containment in the scope bbox), not the parent hexagon, because descendants do not
  exactly fill the parent. The UI labels coarse cells as an aggregated overview.
* Correction recorded: in the discussion before D20 the assistant first claimed a coarse
  view would need a full table scan because "there is no spatial index"; the user pointed
  out that H3 is the spatial index, and the id-range property was then verified.

## D21 Sample index in the repository and Docker setup
* `data/real.sqlite` (5.1 MB, the index built 2026-12-06) is versioned as the prototype's
  sample dataset, with provenance/attribution in `data/README.md` and a checksum in
  `data/SHA256SUMS`. It contains only cell ids and metadata, no source geometries.
* Docker Compose: `api` (Python 3.13.9-slim, uv 0.10.3, `uv sync --locked`) and `web`
  (Node 24.10.0 build → nginx 1.29.3). Base images pinned by tag + digest. The sample
  index is copied into the API image (no volume, per user requirement), checked against
  the checksum at build time, mode 0444, served with `--read-only` (SQLite `mode=ro`,
  temp tables in memory) by a non-root user on a read-only container filesystem.
* Read-only serving uses the registry stored in the database; the config file only
  supplies region and limits. Before this, `serve` synced the registry from config at
  startup, i.e. it wrote to the database.
* nginx strips `/api` (like the Vite dev proxy); the API runs with `--root-path /api` so
  `/api/docs` references `/api/openapi.json`. Verified: with uvicorn 0.55 / Starlette 1.10,
  `root_path` does not strip the prefix itself (paths under `/api` returned 404).
* Image sizes: API 507 MB (pyogrio's bundled GDAL ~100 MB is only needed for acquisition;
  splitting it into an optional extra was not done), web 81 MB.
* Not containerised: index production (live acquisition), evaluations.

## Assumptions (unverified)
* Planar lon/lat edges are an acceptable geometry model for Norwegian source data at
  res 7–10 (sources whose edges are meant geodesically could differ by < cm–m).
* The supported region bbox (lon −10…35, lat 55…82) covers mainland Norway, Svalbard and
  Jan Mayen; no antimeridian or polar handling is needed.
* Uniformly placed random queries are not representative of real user queries (which
  concentrate where people and data are); precision figures depend on that distribution.
* Default limits (10 000 vertices, 100 000 query cells ≈ 74 000 km² at res 8) are placeholders.
