# Geonorge spatial dataset discovery — prototype

Academic proof of concept (not a production service). Given a search polygon, it
finds datasets in a small curated registry that have registered vector features
in **H3 cells shared with the polygon**. Source data is indexed offline; search
uses only the precomputed dataset–cell occupancy. The governing specification is
[AGENTS.md](AGENTS.md).

**Status:** slice 4. Synthetic fixtures plus all four curated datasets: Grunnvannsborehull
(NGU, OGC API Features, points) and Naturvernområder (Miljødirektoratet, Atom/GeoPackage,
polygons) bounded to a Trondheim pilot bbox; Brannstasjoner (DSB, points) and Turrutebasen
(Kartverket, lines) from complete national files via the Geonorge Download API. See [docs/plan.md](docs/plan.md) and [docs/sources.md](docs/sources.md).

## Run with Docker (recommended)

Requires Docker with Compose v2. Builds pinned images (base images by digest, Python/npm
lockfiles), runs the frontend unit tests during the build, and bakes the sample index
[`data/real.sqlite`](data/README.md) into the API image (served read-only; no volumes, no
network access needed except for the browser's base map tiles from Kartverket).

```bash
docker compose up --build            # http://localhost:8080   (WEB_PORT=9000 to change the port)
docker build --target test .         # optional: run the offline Python test suite in the image environment
```

* Map client: `http://localhost:8080/`
* API (proxied by nginx): `http://localhost:8080/api/...`, interactive docs at `/api/docs`

The API container runs as a non-root user on a read-only filesystem; the build checks
`data/real.sqlite` against `data/SHA256SUMS`. Re-indexing (`gss index`) is a development
task done outside the containers; see [data/README.md](data/README.md).

## Setup (local development)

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

## Real data (bounded pilot)

```bash
uv run gss --config config/datasets.yaml --db data/real.sqlite index    # live fetch: ~80 MB download, ~2.5 min, ~1.6 GB RAM
uv run gss --config config/datasets.yaml --db data/real.sqlite search examples/query_trondheim.geojson
uv run pytest -m live                                                  # opt-in live service test
uv run python experiments/eval_reference.py --dataset 82cd33ef-52dd-4c83-b2d6-e55a0941b33b [--resolution 9]
# datasets with scope 'full' need a query area, e.g. --query-bbox 10.2 63.35 10.6 63.48
```

```bash
uv run python experiments/eval_representative.py   # fixed named polygons x all four datasets, res 8 and 9 (~5 min)
uv run python experiments/summarize.py             # regenerate docs/results.md from experiments/results/*.json
```

Both evaluations compare candidates with direct Shapely intersection on the same acquired
features. **Results summary: [docs/results.md](docs/results.md)** (generated); narrative and
superseded runs: [docs/experiment-log.md](docs/experiment-log.md).

## Map client

A React + OpenLayers test client is in [frontend/](frontend/README.md):

```bash
uv run gss --config config/datasets.yaml --db data/real.sqlite serve --port 8000
cd frontend && npm install && npm run dev      # http://localhost:5173
```

## API

* `POST /search` — body `{"geometry": <GeoJSON Polygon|MultiPolygon, [lon, lat]>, "include_query_cells": false, "include_matching_cells": false}`.
  Returns `candidates` (≥1 shared cell; exact intersection unverified), `no_cell_match`
  (no shared cell inside the indexed scope — not proof of absence) and `unknown`
  (not indexed, failed, refused, or query outside the indexed scope), plus index scheme,
  resolution and query cell count. Invalid, out-of-region or oversized queries → HTTP 422.
* `GET /datasets` — whole registry with eligibility, declared scope, latest attempt and
  active snapshot (provenance, freshness, cell count).
* `GET /cells?bbox=min_lon,min_lat,max_lon,max_lat[&resolution=r]` — for map display: occupied cells
  (with dataset UUIDs) among the cells overlapping the bbox, clipped to the supported region; >20 000
  cells → 422. `r` from index−4 to index; coarser cells aggregate their index-resolution descendants
  (H3 id range scan) and are display-only.
* `GET /cells/{cell_id}` — per-dataset status of one cell (index resolution or up to 4 levels coarser):
  `occupied`, `not_occupied` (inside the indexed scope) or `unknown` (not indexed / not inside the scope).
* `GET /openapi.json` — machine-readable contract; see [docs/ai-tool.md](docs/ai-tool.md) for an AI tool example.

## Layout

| Path | Concern |
|---|---|
| `src/geonorge_spatialsearch/acquisition.py` | source adapters (local GeoJSON, OGC API Features, WFS 2.0/GML, Geonorge Download API, Atom) + provenance |
| `geometry.py` | CRS / axis-order normalisation to lon/lat, validation, repair logging, supported region |
| `cells.py` | the shared cell-selection policy (indexing and search) |
| `indexer.py` | extraction → cells → snapshot; failure recording |
| `store.py` | SQLite registry, snapshots, cell-first occupancy, atomic publish |
| `search.py`, `api.py`, `cli.py` | search logic, HTTP layer, command line |
| `data/` | `real.sqlite`: the versioned sample index (provenance, licences and checksum in `data/README.md`) |
| `Dockerfile`, `compose.yaml`, `frontend/Dockerfile`, `frontend/nginx.conf` | container setup |
| `config/` | `synthetic_datasets.yaml` (demo), `datasets.yaml` (curated real datasets, unverified) |
| `tests/`, `tests/fixtures/synthetic/` | test suite; deterministic synthetic GeoJSON (also used by the demo config) |
| `scripts/` | one-off utilities (fixture generation) |
| `examples/` | example search polygons |
| `docs/` | plan, decisions, sources, results summary, experiment log, AI tool example |
| `frontend/` | React + OpenLayers map client for testing the API |
| `experiments/` | evaluation scripts (random queries, representative polygons), JSON results, summary generator |

## Known limitations

* Mixed scope: Grunnvannsborehull and Naturvernområder cover only the Trondheim bbox; Brannstasjoner and
  Turrutebasen are national. The Download API adapter supports national files only; Atom one file per dataset.
* Very large query polygons are slow (≈0.36 s for ~24k query cells), dominated by the query cover.
* Live sources can change or be partially loaded during extraction (observed for the Turrutebasen WFS);
  count/stability checks and a drop guard catch some, not all, such cases (docs/decicions.md D15).
* At resolution 8, candidates for site-sized queries (~200 m) are mostly false positives
  (measured precision 0.12; recall 1.0). See the experiment log.
* Cell sharing ≠ feature intersection: candidates can be false positives (covered by a test fixture).
  Matching cell counts are not feature counts or areas.
* Supported region: lon −10…35, lat 55…82. Antimeridian/polar/global behaviour is not supported;
  out-of-region input is rejected, never silently ignored.
* H3 resolutions 7–10 only (the tolerance ε is verified only there). One resolution per store.
* The map client is a local test tool (Vite dev server); it is not deployed anywhere.

See [docs/decicions.md](docs/decicions.md) and [docs/experiment-log.md](docs/experiment-log.md).

## Licence

Code and documentation: [MIT](LICENSE), © 2026 Kartverket.

Data: the sample index [`data/real.sqlite`](data/README.md) and any data fetched by the
acquisition adapters are derived from open datasets under their own licences (NLOD 1.0/2.0,
CC BY 4.0) and are not covered by the MIT licence; see [data/README.md](data/README.md) for
attribution. The map client's base map is © Kartverket.
