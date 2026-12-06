"""Deterministic polygon search over the active occupancy snapshots."""

from __future__ import annotations

import h3
from pyproj import Geod
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from .cells import cover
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


def query_cells(geometry: dict, store: Store, region: Region, limits: SearchLimits) -> tuple[BaseGeometry, set[str]]:
    try:
        geom = parse_query_geometry(geometry, region, limits.max_vertices)
    except GeometryError as exc:
        raise QueryRejected(str(exc)) from exc
    area_m2 = abs(_GEOD.geometry_area_perimeter(geom)[0])
    estimate = area_m2 / h3.average_hexagon_area(store.policy.resolution, "m^2")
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
        if d["eligibility"] not in INDEXABLE_ELIGIBILITY:
            unknown.append({**base, "reason": f"not indexed: eligibility is '{d['eligibility']}'"})
            continue
        if snap is None:
            if attempt["status"] is None:
                reason = "not indexed: no index attempt yet"
            else:
                reason = f"not indexed: latest attempt {attempt['status']}"
                if attempt["error"]:
                    reason += f" ({attempt['error']})"
            unknown.append({**base, "reason": reason})
            continue
        relation = scope_relation(snap["scope"], geom)
        warnings = []
        if attempt["status"] != "succeeded":
            warnings.append(
                f"latest refresh attempt status is '{attempt['status']}'"
                + (f" ({attempt['error']})" if attempt["error"] else "")
                + f"; results come from snapshot created {snap['created_at']}"
            )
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
