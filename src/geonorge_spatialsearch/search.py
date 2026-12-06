"""Deterministic polygon search over the active occupancy snapshots."""

from __future__ import annotations

import h3
from pyproj import Geod
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from .cells import cell_polygon, cover, descendant_range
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


MAX_AGGREGATION_LEVELS = 4  # coarsest display resolution = index resolution - 4


def _check_display_resolution(store: Store, res: int) -> None:
    lo = max(0, store.policy.resolution - MAX_AGGREGATION_LEVELS)
    if not lo <= res <= store.policy.resolution:
        raise QueryRejected(f"display resolution {res} outside {lo}..{store.policy.resolution}")


def viewport_occupancy(
    store: Store, bbox: tuple[float, float, float, float], region: Region, max_cells: int, resolution: int | None = None
) -> dict:
    """Cells overlapping a lon/lat bbox with the datasets that occupy them, for display.

    At the index resolution these are exact occupancy lookups. At a coarser resolution
    each cell is an aggregate over its index-resolution descendants (H3 hierarchy, one
    primary-key range scan per cell); descendants do not exactly fill the parent hexagon.
    The viewport is clipped to the supported region and covered with H3's experimental
    ``overlap`` mode.
    """
    res = store.policy.resolution if resolution is None else resolution
    _check_display_resolution(store, res)
    x0, y0, x1, y1 = bbox
    if not (x0 < x1 and y0 < y1):
        raise QueryRejected("bbox must be min_lon,min_lat,max_lon,max_lat with min < max")
    cx0, cy0 = max(x0, region.min_lon), max(y0, region.min_lat)
    cx1, cy1 = min(x1, region.max_lon), min(y1, region.max_lat)
    base = {"resolution": res, "index_resolution": store.policy.resolution, "aggregated": res < store.policy.resolution}
    if cx0 >= cx1 or cy0 >= cy1:
        return {**base, "bbox": None, "view_cell_count": 0, "cells": []}
    clipped = box(cx0, cy0, cx1, cy1)
    if _estimate_cells(clipped, res) > 2 * max_cells:
        raise QueryRejected(f"viewport needs more than {max_cells} cells at resolution {res}; zoom in or use a coarser resolution")
    shape = h3.LatLngPoly([(cy0, cx0), (cy0, cx1), (cy1, cx1), (cy1, cx0)])
    view = h3.h3shape_to_cells_experimental(shape, res, "overlap")
    if len(view) > max_cells:
        raise QueryRejected(f"viewport covers {len(view)} cells; limit is {max_cells}")
    if base["aggregated"]:
        agg = store.lookup_ranges((c, *descendant_range(c, store.policy.resolution)) for c in view)
        cells = [{"cell": c, "datasets": sorted(u), "occupied_index_cells": sum(u.values())} for c, u in sorted(agg.items())]
    else:
        by_cell: dict[str, list[str]] = {}
        for uuid, found in store.lookup(view).items():
            for c in found:
                by_cell.setdefault(c, []).append(uuid)
        cells = [{"cell": c, "datasets": sorted(u)} for c, u in sorted(by_cell.items())]
    return {**base, "bbox": [cx0, cy0, cx1, cy1], "view_cell_count": len(view), "cells": cells}


def _descendants_relation(scope: dict | None, cell: str, res: int) -> str:
    """Scope relation of the union of a cell's resolution-``res`` descendants (not of the
    parent hexagon, which they do not exactly fill)."""
    if not scope or scope.get("type") != "bbox":
        return scope_relation(scope, cell_polygon(cell))
    import shapely

    pts = shapely.points([(lng, lat) for ch in h3.cell_to_children(cell, res) for lat, lng in h3.cell_to_boundary(ch)])
    inside = shapely.contains_xy(box(*scope["bbox"]), shapely.get_x(pts), shapely.get_y(pts))
    if inside.all():
        return "within"
    return "partial" if inside.any() or box(*scope["bbox"]).intersects(cell_polygon(cell)) else "outside"


def cell_info(store: Store, cell: str) -> dict:
    """Per-dataset status of one cell: occupied, not_occupied or unknown.

    For a cell coarser than the index resolution (display aggregate), "occupied" means at
    least one index-resolution descendant is occupied, and scope relations are evaluated
    on the descendants.
    """
    if not h3.is_valid_cell(cell):
        raise QueryRejected(f"{cell!r} is not a valid H3 cell")
    res = h3.get_resolution(cell)
    try:
        _check_display_resolution(store, res)
    except QueryRejected as exc:
        raise QueryRejected(f"cell resolution {res}: {exc}") from None
    index_res = store.policy.resolution
    aggregated = res < index_res
    if aggregated:
        counts = store.lookup_ranges([(cell, *descendant_range(cell, index_res))]).get(cell, {})
    else:
        counts = {u: 1 for u, cells in store.lookup([cell]).items() if cell in cells}
    out = []
    for d in store.datasets():
        item = {"uuid": d["uuid"], "title": d["title"], "metadata_url": d["metadata_url"], "synthetic": d["synthetic"]}
        reason = not_indexed_reason(d)
        if reason:
            out.append({**item, "status": "unknown", "reason": reason})
            continue
        scope = d["active_snapshot"]["scope"]
        relation = _descendants_relation(scope, cell, index_res) if aggregated else scope_relation(scope, cell_polygon(cell))
        warnings = stale_warnings(d)
        extra = {"occupied_index_cells": counts[d["uuid"]]} if aggregated and d["uuid"] in counts else {}
        if d["uuid"] in counts:
            out.append({**item, "status": "occupied", "scope_relation": relation, "warnings": warnings, **extra})
        elif relation == "within":
            out.append({**item, "status": "not_occupied", "scope_relation": relation, "warnings": warnings})
        else:
            out.append({**item, "status": "unknown", "reason": f"cell is '{relation}' relative to the indexed scope"})
    order = {"occupied": 0, "not_occupied": 1, "unknown": 2}
    out.sort(key=lambda x: (order[x["status"]], x["uuid"]))
    lat, lng = h3.cell_to_latlng(cell)
    notes = [
        "occupied: at least one indexed feature of the dataset touches this cell (not a feature count).",
        "not_occupied: no indexed feature in this cell within the indexed scope; not proof of absence.",
        "unknown: the dataset is not indexed or the cell is not fully inside its indexed scope.",
    ]
    if aggregated:
        notes.insert(0, f"Aggregated display cell (res {res}): statuses refer to its {7 ** (index_res - res)} "
                        f"resolution-{index_res} descendants, which do not exactly fill this hexagon.")
    return {
        "cell": cell,
        "resolution": res,
        "index_resolution": index_res,
        "aggregated": aggregated,
        "center_lonlat": [lng, lat],
        "occupied_count": len(counts),
        "datasets": out,
        "notes": notes,
    }
