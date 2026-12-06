# Frontend (prototype map client)

React 19 + TypeScript + Vite, OpenLayers 10 for the map, h3-js 4.5 to derive H3 cell
outlines for display from the cell ids returned by the API (the API never sends cell
geometry). Base map: Kartverket grey-scale topographic tiles (`cache.kartverket.no`).

```bash
npm install
npm run dev            # http://localhost:5173, proxies /api -> http://127.0.0.1:8000
npm test               # vitest: cell outline axis order, GeoJSON input parsing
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
* Map layers: search polygon, query cells, matching cells of the selected candidate,
  dataset indexed scopes, supported region. Cells are labelled as approximate.
* Datasets tab: registry with licence, eligibility, latest attempt and active snapshot.
