import type { LonLat, QueryGeometry } from './api'

/** Parse user-pasted GeoJSON (geometry, Feature, or single-feature collection). */
export function parseQueryGeoJSON(text: string): QueryGeometry {
  let doc: unknown
  try {
    doc = JSON.parse(text)
  } catch {
    throw new Error('Not valid JSON')
  }
  let g = doc as { type?: string; geometry?: unknown; features?: { geometry?: unknown }[]; coordinates?: unknown }
  if (g?.type === 'FeatureCollection') {
    if (g.features?.length !== 1) throw new Error('FeatureCollection must contain exactly one feature')
    g = g.features[0].geometry as typeof g
  } else if (g?.type === 'Feature') {
    g = g.geometry as typeof g
  }
  if (g?.type !== 'Polygon' && g?.type !== 'MultiPolygon') throw new Error('Geometry must be a Polygon or MultiPolygon')
  if (!Array.isArray(g.coordinates)) throw new Error('Missing coordinates')
  return g as QueryGeometry
}

/** Swap [lat, lon] <-> [lon, lat] in every position (to test axis-order handling). */
export function swapAxes(g: QueryGeometry): QueryGeometry {
  const ring = (r: LonLat[]) => r.map(([a, b]) => [b, a] as LonLat)
  return g.type === 'Polygon'
    ? { type: 'Polygon', coordinates: g.coordinates.map(ring) }
    : { type: 'MultiPolygon', coordinates: g.coordinates.map((p) => p.map(ring)) }
}
