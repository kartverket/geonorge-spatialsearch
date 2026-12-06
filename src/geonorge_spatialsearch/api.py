"""HTTP API (FastAPI/OpenAPI). Thin layer over search.py and store.py."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .config import Config, SearchLimits
from .geometry import Region
from .search import QueryRejected, cell_info, search, viewport_occupancy
from .store import Store

Position = Annotated[list[float], Field(min_length=2, max_length=3, description="[longitude, latitude]")]
Ring = Annotated[list[Position], Field(min_length=4)]


class GeoJSONPolygon(BaseModel):
    type: Literal["Polygon"]
    coordinates: list[Ring] = Field(min_length=1)


class GeoJSONMultiPolygon(BaseModel):
    type: Literal["MultiPolygon"]
    coordinates: list[Annotated[list[Ring], Field(min_length=1)]] = Field(min_length=1)


class SearchRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[[10.39, 63.42], [10.42, 63.42], [10.42, 63.44], [10.39, 63.44], [10.39, 63.42]]],
                    }
                }
            ]
        }
    )
    geometry: GeoJSONPolygon | GeoJSONMultiPolygon = Field(
        discriminator="type", description="Search area, GeoJSON in WGS84 with [longitude, latitude] positions"
    )
    include_query_cells: bool = Field(False, description="Return the H3 cells used for the query (for display)")
    include_matching_cells: bool = Field(False, description="Return matching H3 cells per candidate (for display)")


class SnapshotRef(BaseModel):
    id: int
    created_at: str
    source_retrieved_at: str | None
    source_updated_at: str | None


class DatasetRef(BaseModel):
    uuid: str = Field(description="Geonorge metadata UUID (synthetic for fixtures)")
    title: str
    metadata_url: str | None
    synthetic: bool


class Evaluated(DatasetRef):
    scope_relation: Literal["within", "partial", "outside", "unknown"]
    snapshot: SnapshotRef
    latest_attempt_status: str | None
    warnings: list[str]


class Candidate(Evaluated):
    matching_cell_count: int = Field(description="Distinct shared index cells; NOT a feature count")
    matching_cell_fraction: float = Field(description="matching cells / query cells; NOT an area fraction")
    matching_cells: list[str] | None = None


class Unknown(DatasetRef):
    reason: str
    snapshot: SnapshotRef | None = None


class IndexInfo(BaseModel):
    index_scheme: str
    resolution: int
    method_version: str
    epsilon_deg: float
    h3_version: str
    coordinate_convention: str


class QueryInfo(BaseModel):
    cell_count: int
    area_km2_geodesic: float
    cells: list[str] | None = None


class Universe(BaseModel):
    registry_dataset_count: int
    evaluated_dataset_count: int
    unknown_dataset_count: int


class SearchResponse(BaseModel):
    index: IndexInfo
    query: QueryInfo
    search_universe: Universe
    candidates: list[Candidate] = Field(description="Sorted by matching_cell_count desc, then uuid; not a relevance score")
    no_cell_match: list[Evaluated]
    unknown: list[Unknown]
    notes: list[str]


def create_app(store: Store, region: Region, limits: SearchLimits) -> FastAPI:
    app = FastAPI(
        title="Geonorge spatial dataset discovery (prototype)",
        version="0.1.0",
        description=(
            "Experimental proof of concept. Finds datasets in a small curated registry whose indexed "
            "features occupy H3 cells shared with a query polygon. Results are approximate candidates, "
            "not verified intersections."
        ),
    )

    @app.post(
        "/search",
        response_model=SearchResponse,
        response_model_exclude_none=True,
        operation_id="search_datasets_by_polygon",
        summary="Find candidate datasets for a polygon",
    )
    def post_search(req: SearchRequest) -> dict:
        try:
            return search(
                store,
                req.geometry.model_dump(),
                region,
                limits,
                include_query_cells=req.include_query_cells,
                include_matching_cells=req.include_matching_cells,
            )
        except QueryRejected as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/datasets", operation_id="list_datasets", summary="Registry with eligibility and index status")
    def get_datasets() -> dict:
        return {"index": store.policy.describe(), "supported_region_lonlat": region.as_list(), "datasets": store.datasets()}

    @app.get(
        "/cells",
        operation_id="viewport_occupancy",
        summary="Occupied cells (with dataset UUIDs) in a lon/lat bbox for map display; coarser resolutions aggregate the index hierarchy",
    )
    def get_cells(
        bbox: Annotated[str, Query(description="min_lon,min_lat,max_lon,max_lat (WGS84)")],
        resolution: Annotated[
            int | None, Query(description="display resolution (index resolution - 4 .. index resolution); default index")
        ] = None,
    ) -> dict:
        try:
            parts = tuple(float(v) for v in bbox.split(","))
            if len(parts) != 4:
                raise ValueError
        except ValueError:
            raise HTTPException(status_code=422, detail="bbox must be four comma-separated numbers") from None
        try:
            return viewport_occupancy(store, parts, region, limits.max_view_cells, resolution)
        except QueryRejected as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/cells/{cell_id}", operation_id="cell_info", summary="Per-dataset status of one index cell")
    def get_cell(cell_id: str) -> dict:
        try:
            return cell_info(store, cell_id)
        except QueryRejected as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    return app


def app_from_config(config: Config, db_path: str, *, read_only: bool = False) -> FastAPI:
    """Build the app. Read-only serving uses the registry stored in the database as is
    (config supplies only region and limits); otherwise the registry is synced from config."""
    if read_only:
        store = Store(db_path, read_only=True)
    else:
        store = Store(db_path, config.policy)
        store.sync_registry(config.datasets)
    return create_app(store, config.region, config.limits)
