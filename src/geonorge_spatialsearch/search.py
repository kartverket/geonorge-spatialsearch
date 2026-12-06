"""Deterministic polygon search over the active occupancy snapshots."""

from __future__ import annotations

import h3
from pyproj import Geod
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from .cells import cell_polygon, cover
from .config import INDEXABLE_ELIGIBILITY, SearchLimits
from .geometry import GeometryError, Region, parse_query_geometry
from .store import Store

_GEOD = Geod(ellps="WGS84")

NOTES = [
    "A candidate shares at least one occupied index cell with the query; exact feature intersection is NOT verified.",
    "no_cell_match means no shared cell within the indexed scope; it does not prove that real-world features are absent.",
    "unknown means the dataset could not be evaluated (not indexed, failed, refused, or query outside the indexed scope).",
    "matching_cell_count is not a feature count; matching_cell_fraction is a fraction of query cells, not of area.",
    "Only datasets in this prototype's curated registry are searched; this is not a search of all Geonorge datasets.",
]


class QueryRejected(ValueError):
    pass


def scope_relation(scope: dict | None, query: BaseGeometry) -> str:
    """'within', 'partial', 'outside' or 'unknown' for the query vs an indexed scope."""
    if not scope:
        return "unknown"
    if scope.get("type") == "full":
        return "within"
    if scope.get("type") == "bbox":
        area = box(*scope["bbox"])
        if query.within(area):
            return "within"
        return "partial" if query.intersects(area) else "outside"
    return "unknown"


def not_indexed_reason(d: dict) -> str | None:
    """Why a registry dataset has no usable snapshot, or None if it has one."""
    if d["eligibility"] not in INDEXABLE_ELIGIBILITY:
        return f"not indexed: eligibility is '{d['eligibility']}'"
    if d["active_snapshot"] is None:
        attempt = d["latest_attempt"]
        if attempt["status"] is None:
            return "not indexed: no index attempt yet"
        return f"not indexed: latest attempt {attempt['status']}" + (f" ({attempt['error']})" if attempt["error"] else "")
    return None


def stale_warnings(d: dict) -> list[str]:
    attempt, snap = d["latest_attempt"], d["active_snapshot"]
    if attempt["status"] == "succeeded":
        return []
    return [
        f"latest refresh attempt status is '{attempt['status']}'"
        + (f" ({attempt['error']})" if attempt["error"] else "")
        + f"; results come from snapshot created {snap['created_at']}"
    ]


def _estimate_cells(geom: BaseGeometry, res: int) -> float:
    """Geodesic area / area of the cell at the centroid. The global average cell area
    (h3.average_hexagon_area) is ~1.6x too large at Norwegian latitudes (measured)."""
    c = geom.centroid
    local = h3.cell_area(h3.latlng_to_cell(c.y, c.x, res), "m^2")
    return abs(_GEOD.geometry_area_perimeter(geom)[0]) / local


def query_cells(geometry: dict, store: Store, region: Region, limits: SearchLimits) -> tuple[BaseGeometry, set[str]]:
    try:
        geom = parse_query_geometry(geometry, region, limits.max_vertices)
    except GeometryError as exc:
        raise QueryRejected(str(exc)) from exc
    area_m2 = abs(_GEOD.geometry_area_perimeter(geom)[0])
    estimate = _estimate_cells(geom, store.policy.resolution)
    if estimate > 1.5 * limits.max_query_cells:
        raise QueryRejected(
            f"query area ~{area_m2 / 1e6:.0f} km2 needs ~{estimate:.0f} cells; limit is {limits.max_query_cells}"
        )
    cells = cover(geom, store.policy)
    if len(cells) > limits.max_query_cells:
        raise QueryRejected(f"query covers {len(cells)} cells; limit is {limits.max_query_cells}")
    return geom, cells


def search(
    store: Store,
    geometry: dict,
    region: Region,
    limits: SearchLimits,
    *,
    include_query_cells: bool = False,
    include_matching_cells: bool = False,
) -> dict:
    geom, cells = query_cells(geometry, store, region, limits)
    matches = store.lookup(cells)
    candidates, no_match, unknown = [], [], []
    for d in store.datasets():
        base = {"uuid": d["uuid"], "title": d["title"], "metadata_url": d["metadata_url"], "synthetic": d["synthetic"]}
        attempt = d["latest_attempt"]
        snap = d["active_snapshot"]
        reason = not_indexed_reason(d)
        if reason:
            unknown.append({**base, "reason": reason})
            continue
        relation = scope_relation(snap["scope"], geom)
        warnings = stale_warnings(d)
        if relation != "within":
            warnings.append(f"query scope relation to indexed scope is '{relation}'; outside the scope nothing is known")
        info = {
            **base,
            "scope_relation": relation,
            "snapshot": {
                "id": snap["id"],
                "created_at": snap["created_at"],
                "source_retrieved_at": snap["source_retrieved_at"],
                "source_updated_at": snap["source_updated_at"],
            },
            "latest_attempt_status": attempt["status"],
            "warnings": warnings,
        }
        hit = matches.get(d["uuid"], set())
        if hit:
            item = {
                **info,
                "matching_cell_count": len(hit),
                "matching_cell_fraction": round(len(hit) / len(cells), 6),
            }
            if include_matching_cells:
                item["matching_cells"] = sorted(hit)
            candidates.append(item)
        elif relation == "within":
            no_match.append(info)
        else:
            unknown.append({**base, "reason": f"no cell match inside indexed scope, but query is '{relation}' relative to it", "snapshot": info["snapshot"]})
    candidates.sort(key=lambda c: (-c["matching_cell_count"], c["uuid"]))
    no_match.sort(key=lambda c: c["uuid"])
    unknown.sort(key=lambda c: c["uuid"])
    return {
        "index": store.policy.describe(),
        "query": {
            "cell_count": len(cells),
            "area_km2_geodesic": round(abs(_GEOD.geometry_area_perimeter(geom)[0]) / 1e6, 6),
            **({"cells": sorted(cells)} if include_query_cells else {}),
        },
        "search_universe": {
            "registry_dataset_count": len(candidates) + len(no_match) + len(unknown),
            "evaluated_dataset_count": len(candidates) + len(no_match),
            "unknown_dataset_count": len(unknown),
        },
        "candidates": candidates,
        "no_cell_match": no_match,
        "unknown": unknown,
        "notes": NOTES,
    }


# --- Display helpers for the map client (not part of polygon search) -------------------


def viewport_occupancy(store: Store, bbox: tuple[float, float, float, float], region: Region, max_cells: int) -> dict:
    """Occupied cells (with dataset UUIDs) among the cells overlapping a lon/lat bbox.

    For display only: the viewport is clipped to the supported region and covered with
    H3's experimental ``overlap`` mode. Counts are exact lookups in active snapshots.
    """
    x0, y0, x1, y1 = bbox
    if not (x0 < x1 and y0 < y1):
        raise QueryRejected("bbox must be min_lon,min_lat,max_lon,max_lat with min < max")
    cx0, cy0 = max(x0, region.min_lon), max(y0, region.min_lat)
    cx1, cy1 = min(x1, region.max_lon), min(y1, region.max_lat)
    if cx0 >= cx1 or cy0 >= cy1:
        return {"resolution": store.policy.resolution, "bbox": None, "view_cell_count": 0, "cells": []}
    clipped = box(cx0, cy0, cx1, cy1)
    if _estimate_cells(clipped, store.policy.resolution) > 2 * max_cells:
        raise QueryRejected(f"viewport needs more than {max_cells} cells; zoom in")
    shape = h3.LatLngPoly([(cy0, cx0), (cy0, cx1), (cy1, cx1), (cy1, cx0)])
    view = h3.h3shape_to_cells_experimental(shape, store.policy.resolution, "overlap")
    if len(view) > max_cells:
        raise QueryRejected(f"viewport covers {len(view)} cells; limit is {max_cells}; zoom in")
    by_cell: dict[str, list[str]] = {}
    for uuid, cells in store.lookup(view).items():
        for c in cells:
            by_cell.setdefault(c, []).append(uuid)
    return {
        "resolution": store.policy.resolution,
        "bbox": [cx0, cy0, cx1, cy1],
        "view_cell_count": len(view),
        "cells": [{"cell": c, "datasets": sorted(u)} for c, u in sorted(by_cell.items())],
    }


def cell_info(store: Store, cell: str) -> dict:
    """Per-dataset status of one index cell: occupied, not_occupied or unknown."""
    if not h3.is_valid_cell(cell):
        raise QueryRejected(f"{cell!r} is not a valid H3 cell")
    if h3.get_resolution(cell) != store.policy.resolution:
        raise QueryRejected(f"cell resolution {h3.get_resolution(cell)} differs from index resolution {store.policy.resolution}")
    geom = cell_polygon(cell)
    occupied = {u for u, cells in store.lookup([cell]).items() if cell in cells}
    out = []
    for d in store.datasets():
        item = {"uuid": d["uuid"], "title": d["title"], "metadata_url": d["metadata_url"], "synthetic": d["synthetic"]}
        reason = not_indexed_reason(d)
        if reason:
            out.append({**item, "status": "unknown", "reason": reason})
            continue
        relation = scope_relation(d["active_snapshot"]["scope"], geom)
        warnings = stale_warnings(d)
        if d["uuid"] in occupied:
            out.append({**item, "status": "occupied", "scope_relation": relation, "warnings": warnings})
        elif relation == "within":
            out.append({**item, "status": "not_occupied", "scope_relation": relation, "warnings": warnings})
        else:
            out.append({**item, "status": "unknown", "reason": f"cell is '{relation}' relative to the indexed scope"})
    order = {"occupied": 0, "not_occupied": 1, "unknown": 2}
    out.sort(key=lambda x: (order[x["status"]], x["uuid"]))
    lat, lng = h3.cell_to_latlng(cell)
    return {
        "cell": cell,
        "resolution": store.policy.resolution,
        "center_lonlat": [lng, lat],
        "occupied_count": len(occupied),
        "datasets": out,
        "notes": [
            "occupied: at least one indexed feature of the dataset touches this cell (not a feature count).",
            "not_occupied: no indexed feature in this cell within the indexed scope; not proof of absence.",
            "unknown: the dataset is not indexed or the cell is not fully inside its indexed scope.",
        ],
    }
