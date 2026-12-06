# Frontend (prototype map client)

React 19 + TypeScript + Vite, OpenLayers 10 for the map, h3-js 4.5 to derive H3 cell
outlines for display from the cell ids returned by the API (the API never sends cell
geometry). Base map: Kartverket grey-scale topographic tiles (`cache.kartverket.no`).

```bash
npm install
npm run dev            # http://localhost:5173, proxies /api -> http://127.0.0.1:8000
npm test               # vitest: cell outline axis order, colour ramp, viewport cover parity, GeoJSON parsing
npm run build && npm run lint
```

Start the API first (from the repository root), e.g. on the real pilot index:

```bash
uv run gss --config config/datasets.yaml --db data/real.sqlite serve --port 8000
```

If port 8000 is taken, run the API on another port and point the proxy at it:
`GSS_API=http://127.0.0.1:8765 npm run dev`. `VITE_API_BASE` overrides the `/api` prefix.

## What it shows

* Draw / edit (drag vertices) a search polygon, or use an example or pasted GeoJSON
  (WGS84, `[longitude, latitude]`). "Swap axes (test)" sends `[lat, lon]` to check that
  the API rejects it.
* Results in three separate groups: candidates (≥1 shared cell), no cell match (not proof
  of absence), unknown (with reason), plus index resolution, query cell count and the
  searched registry size.
* H3 choropleth: the grid is drawn for the whole viewport at the finest resolution (index
  down to index−4) whose cells are ≥ 14 px wide and that needs ≤ 20 000 cells. Coarser
  cells are an aggregated overview of their index-resolution descendants. Cells are coloured by the number of registry datasets
  with ≥1 indexed feature in the cell (0 = almost transparent, 1..N light → dark blue, N =
  registry size). Cells of the last search's query cover use a green ramp. Cells whose
  count is not loaded yet are drawn as outlines only, never as 0.
* Click a cell: the Cell tab lists every dataset as occupied / not occupied / unknown; for
  overview cells also the number of occupied index cells inside, and "Zoom to cell".
* Other layers: search polygon, matching cells of the selected candidate (red outline),
  clicked cell (black outline), dataset indexed scopes, supported region.
* Datasets tab: registry with licence, eligibility, latest attempt and active snapshot.
