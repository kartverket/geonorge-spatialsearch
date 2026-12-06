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

## Later slices (not started)

1. Verify the curated datasets (`config/datasets.yaml`): UUIDs, licences, endpoints, layers, CRS.
   Until verified they are marked `eligibility: unverified` and the indexer refuses them.
2. Source adapters per dataset: Geonorge Download API, WFS, OGC API Features (live), Atom.
3. Minimal OpenLayers map client (draw polygon, show query cells and candidates).
4. Evaluation against direct Shapely intersection on the same acquired features; index size,
   production time, query latency; optionally a second resolution.

## Explicitly out of scope for now

Large-scale acquisition, multiple storage engines, multi-resolution indexing, S2 comparison,
live LLM demo, production deployment.
