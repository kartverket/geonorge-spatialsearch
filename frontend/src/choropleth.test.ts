import { describe, expect, it } from 'vitest'
import { bboxCells, cellColor, cellRing, chooseResolution, clipBBox, estimateCells } from './choropleth'

// Values cross-checked against h3-py 4.5.1 (the backend binding).
const CELL = '8808158dc7fffff' // contains lon 10.4, lat 63.43 at res 8

describe('cellRing', () => {
  it('is a closed ring in [lon, lat] order', () => {
    const ring = cellRing(CELL)
    expect(ring).toHaveLength(7)
    expect(ring[0]).toEqual(ring[6])
    expect(ring[0][0]).toBeCloseTo(10.389660100966845, 9)
    expect(ring[0][1]).toBeCloseTo(63.43131272827155, 9)
  })
})

describe('bboxCells', () => {
  it('matches the server-side overlap cover (h3-py gives 276 cells for this box)', () => {
    expect(bboxCells([10.3, 63.4, 10.5, 63.5], 8)).toHaveLength(276)
  })
})

describe('estimateCells', () => {
  it('is within 10% of the actual cover for a viewport-sized box', () => {
    const b: [number, number, number, number] = [10.0, 63.0, 10.6, 63.3]
    const actual = bboxCells(b, 8).length
    expect(Math.abs(estimateCells(b, 8) - actual) / actual).toBeLessThan(0.1)
  })
})

describe('cellColor', () => {
  it('maps 1..max to light..dark, keeps 0 distinct and clamps', () => {
    expect(cellColor(0, 4, false).fill).toBe('rgba(222,235,247,0.12)')
    expect(cellColor(1, 4, false).fill).toBe('rgba(158,202,225,0.45)')
    expect(cellColor(4, 4, false).fill).toBe('rgba(8,48,107,0.80)')
    expect(cellColor(9, 4, false).fill).toBe(cellColor(4, 4, false).fill)
  })
  it('uses a separate (green) ramp for cells in the search area', () => {
    expect(cellColor(4, 4, true).fill).toBe('rgba(0,68,27,0.80)')
    for (const n of [0, 1, 2, 3, 4]) expect(cellColor(n, 4, true).fill).not.toBe(cellColor(n, 4, false).fill)
  })
})

describe('clipBBox', () => {
  it('clips to the region and returns null when disjoint', () => {
    expect(clipBBox([-20, 50, 5, 60], [-10, 55, 35, 82])).toEqual([-10, 55, 5, 60])
    expect(clipBBox([40, 10, 41, 11], [-10, 55, 35, 82])).toBeNull()
  })
})

describe('chooseResolution', () => {
  // ~1000 x 900 px viewports; Web Mercator metres per pixel at OpenLayers zoom z = 156543 / 2^z
  const mpp = (z: number) => 156543.03 / 2 ** z
  it('uses the index resolution when zoomed in and coarser levels when zoomed out', () => {
    expect(chooseResolution([10.35, 63.40, 10.45, 63.44], mpp(13), 8)).toBe(8)
    const regional = chooseResolution([9.0, 63.0, 12.0, 64.0], mpp(9), 8)!
    expect(regional).toBeLessThan(8)
    expect(regional).toBeGreaterThanOrEqual(4)
    expect(chooseResolution([4.0, 57.8, 31.5, 71.3], mpp(5), 8)).toBe(4)
  })
  it('never goes coarser than index - 4 and gives up when that is still too many cells', () => {
    expect(chooseResolution([-10, 55, 35, 82], mpp(1), 8)).toBe(4) // whole supported region fits at res 4
    expect(chooseResolution([-10, 55, 35, 82], mpp(1), 10)).toBeNull() // res 6 would need ~10^5 cells
  })
})
