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

The Download API and Atom are not implemented; those datasets fail explicitly and are
reported as `unknown`.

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

## Assumptions (unverified)
* Planar lon/lat edges are an acceptable geometry model for Norwegian source data at
  res 7–10 (sources whose edges are meant geodesically could differ by < cm–m).
* The supported region bbox (lon −10…35, lat 55…82) covers mainland Norway, Svalbard and
  Jan Mayen; no antimeridian or polar handling is needed.
* Uniformly placed random queries are not representative of real user queries (which
  concentrate where people and data are); precision figures depend on that distribution.
* Default limits (10 000 vertices, 100 000 query cells ≈ 74 000 km² at res 8) are placeholders.
