import { useEffect, useLayoutEffect, useRef } from 'react'
import Map from 'ol/Map'
import View from 'ol/View'
import TileLayer from 'ol/layer/Tile'
import VectorLayer from 'ol/layer/Vector'
import VectorSource from 'ol/source/Vector'
import XYZ from 'ol/source/XYZ'
import GeoJSON from 'ol/format/GeoJSON'
import { Draw, Modify, Snap } from 'ol/interaction'
import { Fill, Stroke, Style, Text } from 'ol/style'
import { fromLonLat, transformExtent } from 'ol/proj'
import { fromExtent } from 'ol/geom/Polygon'
import Feature from 'ol/Feature'
import type { Geometry, Polygon, MultiPolygon } from 'ol/geom'
import 'ol/ol.css'
import type { QueryGeometry } from './api'
import { cellsToFeatures } from './geo'

// Data in GeoJSON is WGS84 [lon, lat]; the map renders in Web Mercator.
const fmt = new GeoJSON({ dataProjection: 'EPSG:4326', featureProjection: 'EPSG:3857' })

export interface ScopeBox {
  label: string
  bbox: [number, number, number, number]
}

interface Props {
  queryGeometry: QueryGeometry | null
  onGeometryChange: (g: QueryGeometry | null) => void
  drawing: boolean
  onDrawEnd: () => void
  queryCells: string[]
  matchingCells: string[]
  scopes: ScopeBox[]
  region: [number, number, number, number] | null
  fitKey: number
}

const styles = {
  query: new Style({ stroke: new Stroke({ color: '#1d4ed8', width: 2 }), fill: new Fill({ color: 'rgba(29,78,216,0.08)' }) }),
  queryCell: new Style({ stroke: new Stroke({ color: 'rgba(37,99,235,0.7)', width: 1 }) }),
  matchCell: new Style({ stroke: new Stroke({ color: '#b91c1c', width: 1.5 }), fill: new Fill({ color: 'rgba(220,38,38,0.35)' }) }),
  region: new Style({ stroke: new Stroke({ color: 'rgba(80,80,80,0.6)', width: 1, lineDash: [2, 6] }) }),
}

function scopeStyle(f: Feature) {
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

function bboxFeature(bbox: [number, number, number, number], props: Record<string, unknown>) {
  const f = new Feature(fromExtent(transformExtent(bbox, 'EPSG:4326', 'EPSG:3857')))
  f.setProperties(props)
  return f
}

export default function MapView(props: Props) {
  const el = useRef<HTMLDivElement>(null)
  const map = useRef<Map | null>(null)
  const sources = useRef({
    query: new VectorSource<Feature<Geometry>>(),
    queryCells: new VectorSource<Feature<Geometry>>(),
    matchCells: new VectorSource<Feature<Geometry>>(),
    scopes: new VectorSource<Feature<Geometry>>(),
    region: new VectorSource<Feature<Geometry>>(),
  })
  const lastEmitted = useRef<string | null>(null)
  const emitRef = useRef<() => void>(() => {})
  const cb = useRef(props)
  useLayoutEffect(() => {
    cb.current = props
  })

  useEffect(() => {
    const s = sources.current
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
        new VectorLayer({ source: s.region, style: styles.region }),
        new VectorLayer({ source: s.scopes, style: (f) => scopeStyle(f as Feature) }),
        new VectorLayer({ source: s.queryCells, style: styles.queryCell }),
        new VectorLayer({ source: s.matchCells, style: styles.matchCell }),
        new VectorLayer({ source: s.query, style: styles.query }),
      ],
      view: new View({ center: fromLonLat([10.4, 63.42]), zoom: 11 }),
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
    map.current = m
    emitRef.current = emit
    return () => m.setTarget(undefined)
  }, [])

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
    const s = sources.current.queryCells
    s.clear()
    s.addFeatures(fmt.readFeatures({ type: 'FeatureCollection', features: cellsToFeatures(props.queryCells) }))
  }, [props.queryCells])

  useEffect(() => {
    const s = sources.current.matchCells
    s.clear()
    s.addFeatures(fmt.readFeatures({ type: 'FeatureCollection', features: cellsToFeatures(props.matchingCells) }))
  }, [props.matchingCells])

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

  return <div ref={el} className="map" />
}
