// Types mirror the FastAPI models in src/geonorge_spatialsearch/api.py.

export type LonLat = [number, number]

export interface GeoJSONPolygon {
  type: 'Polygon'
  coordinates: LonLat[][]
}

export interface GeoJSONMultiPolygon {
  type: 'MultiPolygon'
  coordinates: LonLat[][][]
}

export type QueryGeometry = GeoJSONPolygon | GeoJSONMultiPolygon

export interface IndexInfo {
  index_scheme: string
  resolution: number
  method_version: string
  epsilon_deg: number
  h3_version: string
  coordinate_convention: string
}

export interface SnapshotRef {
  id: number
  created_at: string
  source_retrieved_at: string | null
  source_updated_at?: string | null
}

export interface DatasetRef {
  uuid: string
  title: string
  metadata_url?: string | null
  synthetic: boolean
}

export type ScopeRelation = 'within' | 'partial' | 'outside' | 'unknown'

export interface Evaluated extends DatasetRef {
  scope_relation: ScopeRelation
  snapshot: SnapshotRef
  latest_attempt_status: string | null
  warnings: string[]
}

export interface Candidate extends Evaluated {
  matching_cell_count: number
  matching_cell_fraction: number
  matching_cells?: string[]
}

export interface Unknown extends DatasetRef {
  reason: string
  snapshot?: SnapshotRef
}

export interface SearchResponse {
  index: IndexInfo
  query: { cell_count: number; area_km2_geodesic: number; cells?: string[] }
  search_universe: { registry_dataset_count: number; evaluated_dataset_count: number; unknown_dataset_count: number }
  candidates: Candidate[]
  no_cell_match: Evaluated[]
  unknown: Unknown[]
  notes: string[]
}

export type Scope = { type: 'bbox'; bbox: [number, number, number, number]; description?: string } | { type: 'full' | 'unknown' }

export interface RegistryDataset {
  uuid: string
  title: string
  metadata_url: string | null
  owner: string | null
  license: string | null
  eligibility: string
  synthetic: boolean
  declared_scope: Scope
  latest_attempt: { status: string | null; started_at: string | null; finished_at: string | null; error: string | null }
  active_snapshot: (SnapshotRef & { scope: Scope; cell_count: number; resolution: number }) | null
}

export interface DatasetsResponse {
  index: IndexInfo
  supported_region_lonlat: [number, number, number, number]
  datasets: RegistryDataset[]
}

const BASE = import.meta.env.VITE_API_BASE ?? '/api'

export class ApiError extends Error {
  readonly status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, init)
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = body?.detail
    const msg = typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : res.statusText
    throw new ApiError(res.status, msg)
  }
  return body as T
}

export function getDatasets(): Promise<DatasetsResponse> {
  return request('/datasets')
}

export function search(geometry: QueryGeometry): Promise<SearchResponse> {
  return request('/search', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ geometry, include_query_cells: true, include_matching_cells: true }),
  })
}

export interface ViewportCells {
  resolution: number
  index_resolution: number
  aggregated: boolean
  bbox: [number, number, number, number] | null
  view_cell_count: number
  cells: { cell: string; datasets: string[]; occupied_index_cells?: number }[]
}

export function getViewportCells(
  bbox: [number, number, number, number],
  resolution: number,
  signal?: AbortSignal,
): Promise<ViewportCells> {
  return request(`/cells?bbox=${bbox.map((v) => v.toFixed(6)).join(',')}&resolution=${resolution}`, { signal })
}

export type CellDatasetStatus = 'occupied' | 'not_occupied' | 'unknown'

export interface CellInfo {
  cell: string
  resolution: number
  index_resolution: number
  aggregated: boolean
  center_lonlat: [number, number]
  occupied_count: number
  datasets: (DatasetRef & {
    status: CellDatasetStatus
    reason?: string
    scope_relation?: ScopeRelation
    warnings?: string[]
    occupied_index_cells?: number
  })[]
  notes: string[]
}

export function getCellInfo(cell: string): Promise<CellInfo> {
  return request(`/cells/${encodeURIComponent(cell)}`)
}
