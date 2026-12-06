import { cellToBoundary } from 'h3-js'
import type { LonLat, QueryGeometry } from './api'

export interface CellFeature {
  type: 'Feature'
  id: string
  properties: { cell: string }
  geometry: { type: 'Polygon'; coordinates: LonLat[][] }
}

/** Cell outlines for display only, derived from H3 ids. Output is [lon, lat]. */
export function cellsToFeatures(cells: Iterable<string>): CellFeature[] {
  return [...new Set(cells)].sort().map((cell) => ({
    type: 'Feature',
    id: cell,
    properties: { cell },
    geometry: { type: 'Polygon', coordinates: [cellToBoundary(cell, true) as LonLat[]] },
  }))
}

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
