import { cellArea, cellToBoundary, latLngToCell, polygonToCellsExperimental, POLYGON_TO_CELLS_FLAGS, UNITS } from 'h3-js'

export type BBox = [number, number, number, number] // min_lon, min_lat, max_lon, max_lat

// Must not exceed the API's max_view_cells (SearchLimits, default 20 000).
export const MAX_GRID_CELLS = 20_000
// Coarsest display resolution = index resolution - MAX_AGGREGATION_LEVELS (as on the server).
export const MAX_AGGREGATION_LEVELS = 4
// Pick the finest resolution whose cells are at least this wide on screen.
export const MIN_CELL_PX = 14

type RGB = [number, number, number]
// ColorBrewer-like sequential ramps, used for counts 1..max; 0 is drawn almost transparent.
const BLUE: [RGB, RGB] = [[158, 202, 225], [8, 48, 107]]
const GREEN: [RGB, RGB] = [[161, 217, 155], [0, 68, 27]]

/** Fill/stroke for a cell with `count` datasets (0..max); green ramp for cells in the search area. */
export function cellColor(count: number, max: number, inQuery: boolean): { fill: string; stroke: string } {
  const stroke = inQuery ? 'rgba(0,109,44,0.8)' : 'rgba(33,113,181,0.45)'
  if (count <= 0 || max <= 0) return { fill: inQuery ? 'rgba(199,233,192,0.35)' : 'rgba(222,235,247,0.12)', stroke }
  const t = max === 1 ? 1 : (Math.min(count, max) - 1) / (max - 1)
  const [a, b] = inQuery ? GREEN : BLUE
  const rgb = a.map((v, i) => Math.round(v + (b[i] - v) * t))
  return { fill: `rgba(${rgb.join(',')},${(0.45 + 0.35 * t).toFixed(2)})`, stroke }
}

export function clipBBox(b: BBox, region: BBox): BBox | null {
  const c: BBox = [Math.max(b[0], region[0]), Math.max(b[1], region[1]), Math.min(b[2], region[2]), Math.min(b[3], region[3])]
  return c[0] < c[2] && c[1] < c[3] ? c : null
}

/** Approximate number of cells needed to cover a lon/lat bbox: spherical area divided by
 * the area of the cell at the bbox centre (the global average cell area is ~1.6x too large
 * at Norwegian latitudes). */
export function estimateCells(b: BBox, res: number): number {
  const R = 6371.0088
  const rad = Math.PI / 180
  const areaKm2 = R * R * (b[2] - b[0]) * rad * Math.abs(Math.sin(b[3] * rad) - Math.sin(b[1] * rad))
  const centre = latLngToCell((b[1] + b[3]) / 2, (b[0] + b[2]) / 2, res)
  return areaKm2 / cellArea(centre, UNITS.km2)
}

/** Cells overlapping a lon/lat bbox; same H3 containment mode as GET /cells on the server. */
export function bboxCells(b: BBox, res: number): string[] {
  const ring = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]], [b[0], b[1]]]
  return polygonToCellsExperimental(ring, res, POLYGON_TO_CELLS_FLAGS.containmentOverlapping, true)
}

/** Closed cell outline in [lon, lat] order (GeoJSON), for display only. */
export function cellRing(cell: string): [number, number][] {
  return cellToBoundary(cell, true) as [number, number][]
}

/**
 * Display resolution for a viewport: the finest resolution between index-4 and index
 * whose cells are >= MIN_CELL_PX wide on screen and that needs <= MAX_GRID_CELLS cells.
 * `metersPerPixel` is the Web Mercator map resolution. Returns null if even the
 * coarsest allowed resolution needs too many cells.
 */
export function chooseResolution(b: BBox, metersPerPixel: number, indexRes: number): number | null {
  const lat = (b[1] + b[3]) / 2
  const groundPerPixel = metersPerPixel * Math.cos((lat * Math.PI) / 180)
  const coarsest = Math.max(0, indexRes - MAX_AGGREGATION_LEVELS)
  for (let r = indexRes; r >= coarsest; r--) {
    const centre = latLngToCell(lat, (b[0] + b[2]) / 2, r)
    const widthPx = Math.sqrt(cellArea(centre, UNITS.m2)) / groundPerPixel
    if (widthPx >= MIN_CELL_PX && estimateCells(b, r) <= MAX_GRID_CELLS) return r
  }
  return estimateCells(b, coarsest) <= MAX_GRID_CELLS ? coarsest : null
}
