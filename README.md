# Geonorge spatial dataset discovery — prototype

Academic proof of concept (not a production service). Given a search polygon, it
finds datasets in a small curated registry that have registered vector features
in **H3 cells shared with the polygon**. Source data is indexed offline; search
uses only the precomputed dataset–cell occupancy. The governing specification is
[AGENTS.md](AGENTS.md).

**Status:** slice 1 only. Runs on **synthetic fixtures**; the curated real datasets in
`config/datasets.yaml` are not yet verified or acquired (see [docs/plan.md](docs/plan.md)).

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.13. Dependencies are pinned in
`pyproject.toml` / `uv.lock`.

```bash
uv sync
uv run pytest            # offline test suite (live tests are opt-in: -m live)
```

## Demo (synthetic data)

```bash
uv run python scripts/make_synthetic_fixtures.py         # regenerate fixtures (deterministic)
uv run gss --config config/synthetic_datasets.yaml --db data/index.sqlite index
uv run gss --db data/index.sqlite search examples/query_trondheim.geojson
uv run gss --db data/index.sqlite serve                  # http://127.0.0.1:8000/docs
```

`--config` defaults to `config/synthetic_datasets.yaml` and `--db` to `data/index.sqlite`.
`index` prints one JSON line per dataset; the dataset whose source file is missing on
purpose fails and is reported as `unknown` in searches. `--strict` makes any failure exit 1.

```bash
curl -s -X POST localhost:8000/search -H 'content-type: application/json' \
  -d '{"geometry":{"type":"Polygon","coordinates":[[[10.38,63.41],[10.46,63.41],[10.46,63.45],[10.38,63.45],[10.38,63.41]]]}}'
```

## API

* `POST /search` — body `{"geometry": <GeoJSON Polygon|MultiPolygon, [lon, lat]>, "include_query_cells": false, "include_matching_cells": false}`.
  Returns `candidates` (≥1 shared cell; exact intersection unverified), `no_cell_match`
  (no shared cell inside the indexed scope — not proof of absence) and `unknown`
  (not indexed, failed, refused, or query outside the indexed scope), plus index scheme,
  resolution and query cell count. Invalid, out-of-region or oversized queries → HTTP 422.
* `GET /datasets` — whole registry with eligibility, declared scope, latest attempt and
  active snapshot (provenance, freshness, cell count).
* `GET /openapi.json` — machine-readable contract; see [docs/ai-tool.md](docs/ai-tool.md) for an AI tool example.

## Layout

| Path | Concern |
|---|---|
| `src/geonorge_spatialsearch/acquisition.py` | source adapters (local GeoJSON; OGC API Features paging logic) + provenance |
| `geometry.py` | CRS / axis-order normalisation to lon/lat, validation, repair logging, supported region |
| `cells.py` | the shared cell-selection policy (indexing and search) |
| `indexer.py` | extraction → cells → snapshot; failure recording |
| `store.py` | SQLite registry, snapshots, cell-first occupancy, atomic publish |
| `search.py`, `api.py`, `cli.py` | search logic, HTTP layer, command line |
| `config/` | `synthetic_datasets.yaml` (demo), `datasets.yaml` (curated real datasets, unverified) |
| `tests/`, `tests/fixtures/synthetic/` | test suite; deterministic synthetic GeoJSON (also used by the demo config) |
| `scripts/` | one-off utilities (fixture generation) |
| `examples/` | example search polygons |
| `docs/` | plan, decisions, experiment log, AI tool example |
| `frontend/` | reserved for the minimal OpenLayers map client (not started) |
| `experiments/` | reserved for evaluation scripts against reference intersections (not started) |

## Known limitations

* Only synthetic data has been indexed. Only the `local_file` acquisition type is wired up;
  OGC API Features paging logic exists but is tested offline only. WFS, Download API and Atom are not implemented.
* Cell sharing ≠ feature intersection: candidates can be false positives (covered by a test fixture).
  Matching cell counts are not feature counts or areas.
* Supported region: lon −10…35, lat 55…82. Antimeridian/polar/global behaviour is not supported;
  out-of-region input is rejected, never silently ignored.
* H3 resolutions 7–10 only (the tolerance ε is verified only there). One resolution per store.
* No map client yet.

See [docs/decicions.md](docs/decicions.md) and [docs/experiment-log.md](docs/experiment-log.md).
