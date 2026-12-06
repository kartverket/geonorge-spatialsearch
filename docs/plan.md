# Implementation plan (prototype)

Governing specification: [AGENTS.md](../AGENTS.md). This plan covers the first
vertical slice and lists what is deliberately deferred.

## Slice 1 — synthetic vertical slice (this iteration)

| Step | Module | Content |
|---|---|---|
| 1 | `cells.py` | One cell-selection policy shared by indexing and search (H3 v4, fixed resolution, planar lon/lat intersection with tolerance ε). |
| 2 | `geometry.py` | GeoJSON parsing, CRS/axis-order normalisation to lon/lat, validation, explicit repair logging, supported-region check. |
| 3 | `acquisition.py` | Local GeoJSON reader with provenance; OGC API Features pagination logic (offline-tested with an injected fetcher, no live harvesting). |
| 4 | `indexer.py` | Extraction → normalised geometry → per-dataset cell set → validated snapshot; failure recording. |
| 5 | `store.py` | SQLite: dataset registry, snapshot metadata, cell-first occupancy table; atomic per-dataset publish; attempt status separate from active snapshot. |
| 6 | `search.py`, `api.py` | Deterministic polygon search (`POST /search`, `GET /datasets`) with candidate / no-cell-match / unknown classification and scope warnings. |
| 7 | `cli.py` | `gss index`, `gss search`, `gss serve`. |
| 8 | `tests/` | Correctness-critical tests listed in AGENTS.md using deterministic synthetic fixtures. |

## Slice 2 — first real source (done)

Verified the four curated datasets against the catalogue ([sources.md](sources.md)), implemented
bounded OGC API Features acquisition (Grunnvannsborehull, Trondheim pilot bbox), and ran the
first reference evaluation ([experiment-log.md](experiment-log.md)).

## Slice 3 — lines via WFS (done)

Turrutebasen via WFS 2.0 (GML read by GDAL/pyogrio), count and stability checks, per-part
drop guard, reference evaluation for lines.

## Slice 4 — Download API and Atom (done)

Brannstasjoner via the Geonorge Download API (national GML), Naturvernområder via Atom
(Trøndelag GPKG filtered to the pilot bbox), reference evaluation for real polygons.
All four curated datasets are indexed. Turrutebasen moved to the Download API national
file (user decision); lookup join order fixed for large snapshots.

## Map client (done)

React + OpenLayers test client in `frontend/` (draw/edit polygon, search, candidates /
no cell match / unknown, query and matching cells, scopes, dataset registry). H3
choropleth of datasets per cell with green search-area cells and clickable cell details
(`GET /cells`, `GET /cells/{id}`).

## Closing (done)

Representative-polygon evaluation, generated results summary (docs/results.md), AI tool
example regenerated against the real index, fresh-copy reproducibility check (README).

## Later slices (not started)

1. Extend the evaluation (`experiments/eval_reference.py`) to multi-dataset queries and
   more realistic query placement.

## Explicitly out of scope for now

Large-scale acquisition, multiple storage engines, multi-resolution indexing, S2 comparison,
live LLM demo, production deployment.
