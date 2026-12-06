import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import Map from 'ol/Map'
import View from 'ol/View'
import TileLayer from 'ol/layer/Tile'
import VectorLayer from 'ol/layer/Vector'
import VectorImageLayer from 'ol/layer/VectorImage'
import VectorSource from 'ol/source/Vector'
import XYZ from 'ol/source/XYZ'
import GeoJSON from 'ol/format/GeoJSON'
import { Draw, Modify, Snap } from 'ol/interaction'
import { Fill, Stroke, Style, Text } from 'ol/style'
import { fromLonLat, toLonLat, transformExtent } from 'ol/proj'
import Polygon, { fromExtent } from 'ol/geom/Polygon'
import Feature, { type FeatureLike } from 'ol/Feature'
import type { Geometry, MultiPolygon } from 'ol/geom'
import { cellToParent, getResolution, latLngToCell } from 'h3-js'
import 'ol/ol.css'
import type { QueryGeometry } from './api'
import { bboxCells, cellColor, cellRing, chooseResolution, clipBBox, MAX_AGGREGATION_LEVELS, type BBox } from './choropleth'

// Data in GeoJSON is WGS84 [lon, lat]; the map renders in Web Mercator.
const fmt = new GeoJSON({ dataProjection: 'EPSG:4326', featureProjection: 'EPSG:3857' })

export interface ScopeBox {
  label: string
  bbox: BBox
}

interface Props {
  queryGeometry: QueryGeometry | null
  onGeometryChange: (g: QueryGeometry | null) => void
  drawing: boolean
  onDrawEnd: () => void
  resolution: number | null
  /** Known dataset counts per cell; cells missing from the map are not loaded yet. */
  occupancy: ReadonlyMap<string, number>
  maxCount: number
  queryCells: string[]
  matchingCells: string[]
  selectedCell: string | null
  onCellClick: (cell: string) => void
  /** Grid cells in view at the chosen display resolution (empty if none), with the clipped bbox. */
  onViewCells: (bbox: BBox | null, cells: string[], resolution: number) => void
  /** Zoom to this cell when `n` changes. */
  zoomTo: { cell: string; n: number } | null
  scopes: ScopeBox[]
  region: BBox | null
  fitKey: number
}

const styles = {
  query: new Style({ stroke: new Stroke({ color: '#1d4ed8', width: 2.5 }) }),
  matchCell: new Style({ stroke: new Stroke({ color: '#dc2626', width: 2.5 }) }),
  selected: new Style({ stroke: new Stroke({ color: '#111827', width: 3.5 }) }),
  region: new Style({ stroke: new Stroke({ color: 'rgba(80,80,80,0.6)', width: 1, lineDash: [2, 6] }) }),
  pending: new Style({ stroke: new Stroke({ color: 'rgba(100,116,139,0.35)', width: 1 }) }),
}

function scopeStyle(f: FeatureLike) {
  return new Style({
    stroke: new Stroke({ color: '#c2410c', width: 2, lineDash: [8, 6] }),
    text: new Text({
      text: f.get('label'),
      font: '12px sans-serif',
      placement: 'line',
      fill: new Fill({ color: '#9a3412' }),
      stroke: new Stroke({ color: 'white', width: 3 }),
    }),
  })
}

function bboxFeature(bbox: BBox, props: Record<string, unknown>) {
  const f = new Feature(fromExtent(transformExtent(bbox, 'EPSG:4326', 'EPSG:3857')))
  f.setProperties(props)
  return f
}

function cellFeature(cell: string): Feature<Geometry> {
  const ring = cellRing(cell).map((p) => fromLonLat(p))
  const f = new Feature<Geometry>(new Polygon([ring]))
  f.setId(cell)
  return f
}

export default function MapView(props: Props) {
  const el = useRef<HTMLDivElement>(null)
  const map = useRef<Map | null>(null)
  const sources = useRef({
    query: new VectorSource<Feature<Geometry>>(),
    grid: new VectorSource<Feature<Geometry>>(),
    matchCells: new VectorSource<Feature<Geometry>>(),
    selected: new VectorSource<Feature<Geometry>>(),
    scopes: new VectorSource<Feature<Geometry>>(),
    region: new VectorSource<Feature<Geometry>>(),
  })
  const gridLayer = useRef<VectorImageLayer<VectorSource<Feature<Geometry>>> | null>(null)
  const featureCache = useRef(new globalThis.Map<string, Feature<Geometry>>())
  const viewCells = useRef<string[]>([])
  const styleCache = useRef(new globalThis.Map<string, Style>())
  const lastEmitted = useRef<string | null>(null)
  const emitRef = useRef<() => void>(() => {})
  const refreshGridRef = useRef<() => void>(() => {})
  const [gridNote, setGridNote] = useState<string | null>(null)
  const cb = useRef(props)
  useLayoutEffect(() => {
    cb.current = props
  })

  const gridRes = useRef<number | null>(null)
  // Query cells (index resolution) mapped to the displayed resolution.
  const queryCellSet = useRef(new Set<string>())

  const updateQuerySet = () => {
    const res = gridRes.current ?? (cb.current.resolution === null ? null : cb.current.resolution - MAX_AGGREGATION_LEVELS)
    queryCellSet.current = new Set(
      res === null ? [] : cb.current.queryCells.map((c) => (getResolution(c) > res ? cellToParent(c, res) : c)),
    )
  }

  // Grid features = cells in view ∪ search-area cells (so the search area stays visible when zoomed out).
  const rebuildGrid = () => {
    const s = sources.current.grid
    const wanted = new Set([...viewCells.current, ...queryCellSet.current])
    const cache = featureCache.current
    if (cache.size > 60_000) {
      for (const k of cache.keys()) if (!wanted.has(k)) cache.delete(k)
    }
    const feats: Feature<Geometry>[] = []
    for (const c of wanted) {
      let f = cache.get(c)
      if (!f) {
        f = cellFeature(c)
        cache.set(c, f)
      }
      feats.push(f)
    }
    s.clear(true)
    s.addFeatures(feats)
  }

  const gridStyle = (f: FeatureLike) => {
    const cell = f.getId() as string
    const { occupancy, maxCount } = cb.current
    const count = occupancy.get(cell)
    if (count === undefined) return styles.pending
    const inQuery = queryCellSet.current.has(cell)
    const key = `${count}|${inQuery ? 1 : 0}|${maxCount}`
    let st = styleCache.current.get(key)
    if (!st) {
      const c = cellColor(count, maxCount, inQuery)
      st = new Style({ fill: new Fill({ color: c.fill }), stroke: new Stroke({ color: c.stroke, width: 1 }) })
      styleCache.current.set(key, st)
    }
    return st
  }

  useEffect(() => {
    const s = sources.current
    const grid = new VectorImageLayer({ source: s.grid, style: gridStyle, imageRatio: 1.5 })
    gridLayer.current = grid
    const m = new Map({
      target: el.current!,
      layers: [
        new TileLayer({
          source: new XYZ({
            url: 'https://cache.kartverket.no/v1/wmts/1.0.0/topograatone/default/webmercator/{z}/{y}/{x}.png',
            attributions: '© <a href="https://www.kartverket.no/">Kartverket</a>',
            maxZoom: 18,
          }),
        }),
        grid,
        new VectorLayer({ source: s.region, style: styles.region }),
        new VectorLayer({ source: s.scopes, style: scopeStyle }),
        new VectorLayer({ source: s.matchCells, style: styles.matchCell }),
        new VectorLayer({ source: s.query, style: styles.query }),
        new VectorLayer({ source: s.selected, style: styles.selected }),
      ],
      view: new View({ center: fromLonLat([10.4, 63.42]), zoom: 12 }),
    })
    const emit = () => {
      const feats = s.query.getFeatures()
      if (!feats.length) {
        lastEmitted.current = null
        cb.current.onGeometryChange(null)
        return
      }
      const g = fmt.writeGeometryObject(feats[0].getGeometry() as Polygon | MultiPolygon, { decimals: 7 }) as QueryGeometry
      lastEmitted.current = JSON.stringify(g)
      cb.current.onGeometryChange(g)
    }
    const modify = new Modify({ source: s.query })
    modify.on('modifyend', emit)
    m.addInteraction(modify)
    m.addInteraction(new Snap({ source: s.query }))

    const refreshGrid = () => {
      const { resolution, region } = cb.current
      const size = m.getSize()
      if (resolution === null || !region || !size) return
      const view = transformExtent(m.getView().calculateExtent(size), 'EPSG:3857', 'EPSG:4326') as BBox
      const bbox = clipBBox(view, region)
      const res = bbox ? chooseResolution(bbox, m.getView().getResolution() ?? 1, resolution) : null
      gridRes.current = res
      if (!bbox || res === null) {
        viewCells.current = []
        setGridNote(bbox ? 'Zoom in to show the H3 grid.' : 'Outside the supported region: no grid.')
        cb.current.onViewCells(null, [], resolution)
      } else {
        viewCells.current = bboxCells(bbox, res)
        setGridNote(
          res < resolution
            ? `Aggregated overview: H3 res ${res}. Each cell summarises its res-${resolution} index cells, which do not exactly fill the hexagon. Zoom in for index cells.`
            : null,
        )
        cb.current.onViewCells(bbox, viewCells.current, res)
      }
      updateQuerySet()
      rebuildGrid()
    }
    refreshGridRef.current = refreshGrid
    m.on('moveend', refreshGrid)
    m.on('singleclick', (e) => {
      const { resolution, drawing } = cb.current
      if (drawing || resolution === null) return
      const [lon, lat] = toLonLat(e.coordinate)
      cb.current.onCellClick(latLngToCell(lat, lon, gridRes.current ?? resolution))
    })
    map.current = m
    emitRef.current = emit
    return () => m.setTarget(undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Recompute the grid once the index resolution / region is known.
  useEffect(() => {
    refreshGridRef.current()
  }, [props.resolution, props.region])

  // Restyle when counts or scale change.
  useEffect(() => {
    gridLayer.current?.changed()
  }, [props.occupancy, props.maxCount])

  useEffect(() => {
    updateQuerySet()
    rebuildGrid()
    gridLayer.current?.changed()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.queryCells])

  // Draw interaction: a new polygon replaces the previous one.
  useEffect(() => {
    const m = map.current
    if (!m || !props.drawing) return
    const s = sources.current
    const draw = new Draw({ source: s.query, type: 'Polygon' })
    draw.on('drawstart', () => s.query.clear())
    draw.on('drawend', () => {
      setTimeout(() => {
        emitRef.current()
        cb.current.onDrawEnd()
      })
    })
    m.addInteraction(draw)
    return () => {
      m.removeInteraction(draw)
    }
  }, [props.drawing])

  // Geometry set from outside (GeoJSON input, example, clear).
  useEffect(() => {
    const s = sources.current
    const json = props.queryGeometry ? JSON.stringify(props.queryGeometry) : null
    if (json === lastEmitted.current) return
    lastEmitted.current = json
    s.query.clear()
    if (props.queryGeometry) {
      const g = fmt.readGeometry(props.queryGeometry)
      if (g) s.query.addFeature(new Feature(g))
    }
  }, [props.queryGeometry])

  useEffect(() => {
    const s = sources.current.query
    const extent = s.getExtent()
    if (props.fitKey && s.getFeatures().length && extent && map.current) {
      map.current.getView().fit(extent, { padding: [60, 60, 60, 60], maxZoom: 16, duration: 300 })
    }
  }, [props.fitKey])

  useEffect(() => {
    if (!props.zoomTo || !map.current) return
    const extent = cellFeature(props.zoomTo.cell).getGeometry()!.getExtent()
    map.current.getView().fit(extent, { padding: [80, 80, 80, 80], duration: 300 })
  }, [props.zoomTo])

  useEffect(() => {
    const s = sources.current.matchCells
    s.clear()
    s.addFeatures(props.matchingCells.map(cellFeature))
  }, [props.matchingCells])

  useEffect(() => {
    const s = sources.current.selected
    s.clear()
    if (props.selectedCell) s.addFeature(cellFeature(props.selectedCell))
  }, [props.selectedCell])

  useEffect(() => {
    const s = sources.current.scopes
    s.clear()
    s.addFeatures(props.scopes.map((sc) => bboxFeature(sc.bbox, { label: sc.label })))
  }, [props.scopes])

  useEffect(() => {
    const s = sources.current.region
    s.clear()
    if (props.region) s.addFeature(bboxFeature(props.region, {}))
  }, [props.region])

  return (
    <>
      <div ref={el} className="map" />
      {gridNote && <div className="grid-note">{gridNote}</div>}
    </>
  )
}
