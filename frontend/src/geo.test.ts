import { describe, expect, it } from 'vitest'
import { parseQueryGeoJSON, swapAxes } from './geo'

describe('parseQueryGeoJSON', () => {
  const poly = { type: 'Polygon', coordinates: [[[10, 63], [10.1, 63], [10.1, 63.1], [10, 63]]] }
  it('accepts geometry, Feature and single-feature collections', () => {
    expect(parseQueryGeoJSON(JSON.stringify(poly))).toEqual(poly)
    expect(parseQueryGeoJSON(JSON.stringify({ type: 'Feature', geometry: poly }))).toEqual(poly)
    expect(parseQueryGeoJSON(JSON.stringify({ type: 'FeatureCollection', features: [{ geometry: poly }] }))).toEqual(poly)
  })
  it('rejects non-polygons, multi-feature collections and invalid JSON', () => {
    expect(() => parseQueryGeoJSON('{"type":"Point","coordinates":[10,63]}')).toThrow(/Polygon/)
    expect(() => parseQueryGeoJSON(JSON.stringify({ type: 'FeatureCollection', features: [{ geometry: poly }, { geometry: poly }] }))).toThrow(/exactly one/)
    expect(() => parseQueryGeoJSON('{')).toThrow(/JSON/)
  })
})

describe('swapAxes', () => {
  it('swaps every position of a MultiPolygon', () => {
    const g = swapAxes({ type: 'MultiPolygon', coordinates: [[[[10, 63], [11, 64], [10, 64], [10, 63]]]] })
    expect(g.coordinates).toEqual([[[[63, 10], [64, 11], [64, 10], [63, 10]]]])
  })
})
