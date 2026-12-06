import { describe, expect, it } from 'vitest'
import { cellsToFeatures, parseQueryGeoJSON, swapAxes } from './geo'

// Cell and boundary values cross-checked against h3-py 4.5.1 (the backend binding).
const CELL = '8808158dc7fffff' // contains lon 10.4, lat 63.43 at res 8

describe('cellsToFeatures', () => {
  it('returns closed [lon, lat] rings, deduplicated and sorted', () => {
    const fs = cellsToFeatures([CELL, CELL])
    expect(fs).toHaveLength(1)
    const ring = fs[0].geometry.coordinates[0]
    expect(ring).toHaveLength(7)
    expect(ring[0]).toEqual(ring[6])
    expect(ring[0][0]).toBeCloseTo(10.389660100966845, 9) // longitude first
    expect(ring[0][1]).toBeCloseTo(63.43131272827155, 9)
  })
})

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
