import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import MapView, { type ScopeBox } from './MapView'
import {
  ApiError,
  getCellInfo,
  getDatasets,
  getViewportCells,
  search,
  type Candidate,
  type CellInfo,
  type DatasetsResponse,
  type QueryGeometry,
  type SearchResponse,
} from './api'
import { parseQueryGeoJSON, swapAxes } from './geo'
import { cellColor, type BBox } from './choropleth'
import './App.css'

const EXAMPLES: Record<string, QueryGeometry> = {
  'Trondheim centre (inside pilot scope)': {
    type: 'Polygon',
    coordinates: [[[10.38, 63.41], [10.46, 63.41], [10.46, 63.45], [10.38, 63.45], [10.38, 63.41]]],
  },
  'Small site, ~200 m': {
    type: 'Polygon',
    coordinates: [[[10.395, 63.43], [10.399, 63.43], [10.399, 63.4318], [10.395, 63.4318], [10.395, 63.43]]],
  },
  'Bergen (outside pilot scope)': {
    type: 'Polygon',
    coordinates: [[[5.3, 60.38], [5.34, 60.38], [5.34, 60.4], [5.3, 60.4], [5.3, 60.38]]],
  },
}

const fmtTime = (s?: string | null) => (s ? s.replace('T', ' ').replace(/\+00:00$/, ' UTC') : 'unknown')

function DatasetTitle({ d }: { d: { title: string; metadata_url?: string | null; synthetic: boolean } }) {
  return (
    <>
      {d.metadata_url ? (
        <a href={d.metadata_url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>
          {d.title}
        </a>
      ) : (
        d.title
      )}
      {d.synthetic && <span className="tag">synthetic</span>}
    </>
  )
}

function Warnings({ items }: { items: string[] }) {
  return (
    <>
      {items.map((w) => (
        <div key={w} className="warning">
          ⚠ {w}
        </div>
      ))}
    </>
  )
}

function CandidateItem({ c, selected, onSelect }: { c: Candidate; selected: boolean; onSelect: () => void }) {
  return (
    <li className={selected ? 'item selected' : 'item'} onClick={onSelect}>
      <div className="row">
        <input type="radio" checked={selected} onChange={onSelect} aria-label={`Show matching cells for ${c.title}`} />
        <DatasetTitle d={c} />
      </div>
      <div className="meta">
        {c.matching_cell_count} shared cell{c.matching_cell_count === 1 ? '' : 's'} (
        {(c.matching_cell_fraction * 100).toFixed(1)}% of query cells) · scope: {c.scope_relation} · indexed{' '}
        {fmtTime(c.snapshot.created_at)}
      </div>
      <Warnings items={c.warnings} />
    </li>
  )
}

export default function App() {
  const [registry, setRegistry] = useState<DatasetsResponse | null>(null)
  const [registryError, setRegistryError] = useState<string | null>(null)
  const [geometry, setGeometry] = useState<QueryGeometry | null>(null)
  const [geojsonText, setGeojsonText] = useState('')
  const [inputError, setInputError] = useState<string | null>(null)
  const [drawing, setDrawing] = useState(false)
  const [fitKey, setFitKey] = useState(0)
  const [result, setResult] = useState<SearchResponse | null>(null)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const [tab, setTab] = useState<'results' | 'cell' | 'datasets'>('results')
  const [occupancy, setOccupancy] = useState<ReadonlyMap<string, number>>(new Map())
  const [viewError, setViewError] = useState<string | null>(null)
  const [selectedCell, setSelectedCell] = useState<string | null>(null)
  const [cellInfo, setCellInfo] = useState<CellInfo | null>(null)
  const [cellError, setCellError] = useState<string | null>(null)
  const [zoomTo, setZoomTo] = useState<{ cell: string; n: number } | null>(null)
  const viewRequest = useRef<{ timer?: number; abort?: AbortController }>({})

  // Load dataset counts for the cells in view (debounced; stale requests are aborted).
  const onViewCells = useCallback((bbox: BBox | null, cells: string[], resolution: number) => {
    const r = viewRequest.current
    window.clearTimeout(r.timer)
    r.abort?.abort()
    if (!bbox || !cells.length) return
    r.timer = window.setTimeout(() => {
      const ctrl = new AbortController()
      r.abort = ctrl
      getViewportCells(bbox, resolution, ctrl.signal)
        .then((res) => {
          const counts = new Map(res.cells.map((c) => [c.cell, c.datasets.length]))
          setOccupancy((prev) => {
            const next = new Map(prev.size > 100_000 ? [] : prev)
            // Cells absent from the response are known to be empty only if both sides
            // covered the viewport with the same cells.
            const complete = res.view_cell_count === cells.length
            if (!complete) console.warn(`viewport cell count differs: server ${res.view_cell_count}, client ${cells.length}`)
            for (const c of cells) {
              const n = counts.get(c)
              if (n !== undefined) next.set(c, n)
              else if (complete) next.set(c, 0)
            }
            return next
          })
          setViewError(null)
        })
        .catch((e) => {
          if (e?.name !== 'AbortError') setViewError(`Cannot load cell counts: ${e?.message ?? e}`)
        })
    }, 250)
  }, [])

  const onCellClick = useCallback((cell: string) => {
    setSelectedCell(cell)
    setCellInfo(null)
    setCellError(null)
    setTab('cell')
    getCellInfo(cell)
      .then(setCellInfo)
      .catch((e) => setCellError(e instanceof ApiError ? `Rejected (HTTP ${e.status}): ${e.message}` : String(e)))
  }, [])

  const loadRegistry = () =>
    getDatasets()
      .then((r) => {
        setRegistry(r)
        setRegistryError(null)
      })
      .catch((e) => setRegistryError(String(e?.message ?? e)))

  useEffect(() => {
    loadRegistry()
  }, [])

  const updateGeometry = (g: QueryGeometry | null, fit = false) => {
    setGeometry(g)
    setGeojsonText(g ? JSON.stringify(g) : '')
    setInputError(null)
    setResult(null)
    setSearchError(null)
    if (fit) setFitKey((k) => k + 1)
  }

  const runSearch = async () => {
    if (!geometry) return
    setLoading(true)
    setSearchError(null)
    try {
      const r = await search(geometry)
      setResult(r)
      setSelected(r.candidates[0]?.uuid ?? null)
      setTab('results')
    } catch (e) {
      setResult(null)
      setSearchError(e instanceof ApiError ? `Rejected (HTTP ${e.status}): ${e.message}` : `Request failed: ${String(e)}`)
    } finally {
      setLoading(false)
    }
  }

  const applyText = () => {
    try {
      updateGeometry(parseQueryGeoJSON(geojsonText), true)
    } catch (e) {
      setInputError((e as Error).message)
    }
  }

  const scopes = useMemo<ScopeBox[]>(() => {
    const byBox = new Map<string, { bbox: ScopeBox['bbox']; titles: string[] }>()
    for (const d of registry?.datasets ?? []) {
      const sc = d.active_snapshot?.scope ?? d.declared_scope
      if (sc.type !== 'bbox') continue
      const key = sc.bbox.join(',')
      const entry = byBox.get(key) ?? { bbox: sc.bbox, titles: [] }
      entry.titles.push(d.title)
      byBox.set(key, entry)
    }
    return [...byBox.values()].map((e) => ({
      bbox: e.bbox,
      label: `indexed scope: ${e.titles.length === 1 ? e.titles[0] : `${e.titles.length} datasets`}`,
    }))
  }, [registry])

  const matchingCells = useMemo(
    () => result?.candidates.find((c) => c.uuid === selected)?.matching_cells ?? [],
    [result, selected],
  )
  const queryCells = useMemo(() => result?.query.cells ?? [], [result])
  const maxCount = registry?.datasets.length ?? 4
  const legendSteps = Array.from({ length: maxCount + 1 }, (_, i) => i)

  return (
    <div className="app">
      <aside className="sidebar">
        <header>
          <h1>Geonorge spatial dataset discovery</h1>
          <p className="disclaimer">
            Prototype. Results are <strong>approximate candidates</strong> based on shared H3 index cells, not verified
            feature intersections.
          </p>
        </header>

        <section>
          <h2>Search area</h2>
          <div className="buttons">
            <button onClick={() => setDrawing((d) => !d)} className={drawing ? 'active' : ''}>
              {drawing ? 'Drawing… double-click to finish' : 'Draw polygon'}
            </button>
            <button onClick={() => updateGeometry(null)} disabled={!geometry}>
              Clear
            </button>
            <button className="primary" onClick={runSearch} disabled={!geometry || loading}>
              {loading ? 'Searching…' : 'Search'}
            </button>
          </div>
          <p className="hint">Drag vertices to edit the polygon. Examples:</p>
          <div className="buttons small">
            {Object.entries(EXAMPLES).map(([name, g]) => (
              <button key={name} onClick={() => updateGeometry(g, true)}>
                {name}
              </button>
            ))}
            <button
              onClick={() => geometry && updateGeometry(swapAxes(geometry))}
              disabled={!geometry}
              title="Swap to [lat, lon] to check that the API rejects the wrong axis order"
            >
              Swap axes (test)
            </button>
          </div>
          <label className="hint" htmlFor="geojson">
            GeoJSON, WGS84 [longitude, latitude]:
          </label>
          <textarea
            id="geojson"
            value={geojsonText}
            onChange={(e) => setGeojsonText(e.target.value)}
            rows={4}
            spellCheck={false}
            placeholder='{"type":"Polygon","coordinates":[[[lon,lat], ...]]}'
          />
          <div className="buttons small">
            <button onClick={applyText} disabled={!geojsonText.trim()}>
              Apply GeoJSON
            </button>
          </div>
          {inputError && <div className="error">{inputError}</div>}
        </section>

        <nav className="tabs">
          <button className={tab === 'results' ? 'active' : ''} onClick={() => setTab('results')}>
            Results
          </button>
          <button className={tab === 'cell' ? 'active' : ''} onClick={() => setTab('cell')}>
            Cell{selectedCell ? ` (${cellInfo?.occupied_count ?? '…'})` : ''}
          </button>
          <button
            className={tab === 'datasets' ? 'active' : ''}
            onClick={() => {
              setTab('datasets')
              loadRegistry()
            }}
          >
            Datasets ({registry?.datasets.length ?? '…'})
          </button>
        </nav>

        {tab === 'results' && (
          <section>
            {searchError && <div className="error">{searchError}</div>}
            {!result && !searchError && <p className="hint">Draw or choose a polygon and press Search.</p>}
            {result && (
              <>
                <div className="summary">
                  <div>
                    Index {result.index.index_scheme.toUpperCase()} res {result.index.resolution} · {result.query.cell_count}{' '}
                    query cells · {result.query.area_km2_geodesic.toFixed(3)} km²
                  </div>
                  <div>
                    Evaluated {result.search_universe.evaluated_dataset_count} of {result.search_universe.registry_dataset_count}{' '}
                    datasets in the prototype registry ({result.search_universe.unknown_dataset_count} unknown). This is not a
                    search of all of Geonorge.
                  </div>
                </div>

                <h3>Candidates ({result.candidates.length})</h3>
                <p className="hint">At least one shared cell; exact overlap not verified. Select to show matching cells.</p>
                {result.candidates.length === 0 ? (
                  <p className="empty">None.</p>
                ) : (
                  <ul>
                    {result.candidates.map((c) => (
                      <CandidateItem key={c.uuid} c={c} selected={c.uuid === selected} onSelect={() => setSelected(c.uuid)} />
                    ))}
                  </ul>
                )}

                <h3>No cell match ({result.no_cell_match.length})</h3>
                <p className="hint">No shared cell inside the indexed scope. Not proof that features are absent.</p>
                {result.no_cell_match.length === 0 ? (
                  <p className="empty">None.</p>
                ) : (
                  <ul>
                    {result.no_cell_match.map((d) => (
                      <li key={d.uuid} className="item">
                        <DatasetTitle d={d} />
                        <div className="meta">indexed {fmtTime(d.snapshot.created_at)}</div>
                        <Warnings items={d.warnings} />
                      </li>
                    ))}
                  </ul>
                )}

                <h3>Unknown ({result.unknown.length})</h3>
                <p className="hint">Could not be evaluated for this area.</p>
                {result.unknown.length === 0 ? (
                  <p className="empty">None.</p>
                ) : (
                  <ul>
                    {result.unknown.map((d) => (
                      <li key={d.uuid} className="item unknown">
                        <DatasetTitle d={d} />
                        <div className="meta">{d.reason}</div>
                      </li>
                    ))}
                  </ul>
                )}

                <details>
                  <summary>Interpretation notes</summary>
                  <ul className="notes">
                    {result.notes.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                </details>
              </>
            )}
          </section>
        )}

        {tab === 'cell' && (
          <section>
            {!selectedCell && <p className="hint">Click a cell on the map to see which datasets occupy it.</p>}
            {cellError && <div className="error">{cellError}</div>}
            {selectedCell && !cellInfo && !cellError && <p className="hint">Loading {selectedCell}…</p>}
            {cellInfo && (
              <>
                <div className="summary">
                  <div>
                    H3 cell <code>{cellInfo.cell}</code> (res {cellInfo.resolution})
                    {cellInfo.aggregated && <span className="tag">aggregated</span>}
                  </div>
                  {cellInfo.aggregated && (
                    <div className="warning">
                      Overview cell: statuses refer to its {7 ** (cellInfo.index_resolution - cellInfo.resolution)} res-
                      {cellInfo.index_resolution} index cells (they do not exactly fill this hexagon).{' '}
                      <button className="link" onClick={() => setZoomTo((z) => ({ cell: cellInfo.cell, n: (z?.n ?? 0) + 1 }))}>
                        Zoom to cell
                      </button>
                    </div>
                  )}
                  <div>
                    Centre {cellInfo.center_lonlat[1].toFixed(5)}° N, {cellInfo.center_lonlat[0].toFixed(5)}° E ·{' '}
                    {cellInfo.occupied_count} of {cellInfo.datasets.length} datasets occupy this cell
                  </div>
                </div>
                <ul>
                  {cellInfo.datasets.map((d) => (
                    <li key={d.uuid} className={`item ${d.status === 'unknown' ? 'unknown' : ''}`}>
                      <div className="row">
                        <span className={`badge ${d.status}`}>{d.status.replace('_', ' ')}</span>
                        <DatasetTitle d={d} />
                      </div>
                      {d.occupied_index_cells !== undefined && (
                        <div className="meta">
                          {d.occupied_index_cells} occupied res-{cellInfo.index_resolution} cell
                          {d.occupied_index_cells === 1 ? '' : 's'} inside
                        </div>
                      )}
                      {d.reason && <div className="meta">{d.reason}</div>}
                      {d.scope_relation && d.scope_relation !== 'within' && (
                        <div className="meta">cell is '{d.scope_relation}' relative to the indexed scope</div>
                      )}
                      <Warnings items={d.warnings ?? []} />
                    </li>
                  ))}
                </ul>
                <details>
                  <summary>Interpretation notes</summary>
                  <ul className="notes">
                    {cellInfo.notes.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                </details>
              </>
            )}
          </section>
        )}

        {tab === 'datasets' && (
          <section>
            {registryError && <div className="error">Cannot load /datasets: {registryError}</div>}
            {registry && (
              <>
                <p className="hint">
                  Index {registry.index.index_scheme.toUpperCase()} res {registry.index.resolution} ({registry.index.method_version}).
                  Supported region (lon/lat): {registry.supported_region_lonlat.join(', ')}.
                </p>
                <ul>
                  {registry.datasets.map((d) => (
                    <li key={d.uuid} className="item">
                      <DatasetTitle d={d} />
                      <div className="meta">
                        {d.owner ?? 'owner unknown'} · licence: {d.license ?? 'unknown'} · eligibility: {d.eligibility}
                      </div>
                      <div className="meta">
                        latest attempt:{' '}
                        <span className={`status ${d.latest_attempt.status ?? 'never'}`}>{d.latest_attempt.status ?? 'never'}</span>{' '}
                        {d.latest_attempt.finished_at && fmtTime(d.latest_attempt.finished_at)}
                      </div>
                      {d.latest_attempt.error && <div className="warning">{d.latest_attempt.error}</div>}
                      <div className="meta">
                        {d.active_snapshot
                          ? `active snapshot #${d.active_snapshot.id}: ${d.active_snapshot.cell_count} cells, created ${fmtTime(d.active_snapshot.created_at)}`
                          : 'no active snapshot'}
                        {' · scope: '}
                        {d.declared_scope.type === 'bbox' ? `bbox ${d.declared_scope.bbox.join(', ')}` : d.declared_scope.type}
                      </div>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        )}

        <footer className="legend">
          <div className="ramp">
            <span>Datasets per cell</span>
            {legendSteps.map((n) => (
              <i key={n} className="step" style={{ background: cellColor(n, maxCount, false).fill, color: n > maxCount / 2 ? 'white' : undefined }} title={`${n}`}>
                {n}
              </i>
            ))}
          </div>
          <div className="ramp">
            <span>…in search area</span>
            {legendSteps.map((n) => (
              <i key={n} className="step" style={{ background: cellColor(n, maxCount, true).fill, color: n > maxCount / 2 ? 'white' : undefined }} title={`${n}`}>
                {n}
              </i>
            ))}
          </div>
          <div className="ramp">
            <span>
              <i className="sw query" /> search polygon
            </span>
            <span>
              <i className="sw mcell" /> matching cells (selected candidate)
            </span>
            <span>
              <i className="sw selcell" /> clicked cell
            </span>
            <span>
              <i className="sw scope" /> indexed scope (bounded datasets)
            </span>
          </div>
          <p className="hint">
            Count = datasets with ≥1 indexed feature in the cell (zoomed out: in any of its index cells). Outside a
            dataset's indexed scope, 0 means unknown for that dataset. Click a cell for details.
          </p>
        </footer>
      </aside>

      <main>
        <MapView
          queryGeometry={geometry}
          onGeometryChange={(g) => updateGeometry(g)}
          drawing={drawing}
          onDrawEnd={() => setDrawing(false)}
          resolution={registry?.index.resolution ?? null}
          occupancy={occupancy}
          maxCount={maxCount}
          queryCells={queryCells}
          matchingCells={matchingCells}
          selectedCell={selectedCell}
          onCellClick={onCellClick}
          onViewCells={onViewCells}
          zoomTo={zoomTo}
          scopes={scopes}
          region={registry?.supported_region_lonlat ?? null}
          fitKey={fitKey}
        />
        <div className="map-label">
          {viewError ?? 'H3 cells show indexed occupancy, an approximation; they are not object locations.'}
        </div>
      </main>
    </div>
  )
}
