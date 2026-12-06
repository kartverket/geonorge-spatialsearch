"""Geometry normalisation and validation.

Internal convention: WGS84 geographic coordinates with x=longitude, y=latitude.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
import shapely
from pyproj import CRS, Transformer
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.geometry.base import BaseGeometry

AxisOrder = Literal["xy", "authority"]
TARGET_CRS = "OGC:CRS84"  # WGS84 with explicit lon/lat axis order


class GeometryError(ValueError):
    pass


@dataclass(frozen=True)
class Region:
    """Supported geographic region (lon/lat bbox). Global support is not claimed."""

    min_lon: float = -10.0
    min_lat: float = 55.0
    max_lon: float = 35.0
    max_lat: float = 82.0

    def contains_bounds(self, bounds: tuple[float, float, float, float]) -> bool:
        x0, y0, x1, y1 = bounds
        return self.min_lon <= x0 and x1 <= self.max_lon and self.min_lat <= y0 and y1 <= self.max_lat

    def as_list(self) -> list[float]:
        return [self.min_lon, self.min_lat, self.max_lon, self.max_lat]


class SourceTransform:
    """Transforms source coordinates to lon/lat.

    ``axis_order="xy"`` means the source coordinates are in east/north (lon/lat)
    order regardless of the CRS definition (e.g. RFC 7946 GeoJSON, most OGC API
    Features responses). ``"authority"`` means coordinates follow the CRS's
    declared axis order (e.g. WFS 2.0 with ``urn:ogc:def:crs:EPSG::4326`` gives
    lat/lon); they are swapped to east/north before transformation.
    """

    def __init__(self, crs: str, axis_order: AxisOrder = "xy") -> None:
        if not crs:
            raise GeometryError("source CRS is unknown; refusing to assume WGS84")
        if axis_order not in ("xy", "authority"):
            raise GeometryError(f"unknown axis order {axis_order!r}")
        self.crs = CRS.from_user_input(crs)
        first = self.crs.axis_info[0].direction.lower() if self.crs.axis_info else "east"
        self.swap = axis_order == "authority" and first in ("north", "south")
        self.transformer = Transformer.from_crs(self.crs, CRS.from_user_input(TARGET_CRS), always_xy=True)

    def __call__(self, geom: BaseGeometry) -> BaseGeometry:
        geom = shapely.force_2d(geom)

        def fn(coords: np.ndarray) -> np.ndarray:
            if self.swap:
                coords = coords[:, ::-1]
            x, y = self.transformer.transform(coords[:, 0], coords[:, 1])
            return np.column_stack([x, y])

        return shapely.transform(geom, fn)


@dataclass
class NormalizedGeometry:
    geometry: BaseGeometry | None
    repair_note: str | None = None


def check_lonlat(geom: BaseGeometry, region: Region) -> None:
    coords = shapely.get_coordinates(geom)
    if not np.isfinite(coords).all():
        raise GeometryError("non-finite coordinates (failed transformation?)")
    x0, y0, x1, y1 = geom.bounds
    if x0 < -180 or x1 > 180 or y0 < -90 or y1 > 90:
        raise GeometryError(f"coordinates outside lon/lat range: bounds={geom.bounds}")
    if not region.contains_bounds(geom.bounds):
        raise GeometryError(
            f"geometry bounds {tuple(round(v, 6) for v in geom.bounds)} outside supported region "
            f"{region.as_list()} (lon/lat); check CRS and axis order"
        )


def normalize_source_geometry(
    geojson_geometry: dict | None, transform: SourceTransform, region: Region
) -> NormalizedGeometry:
    """Parse, transform, validate and (if needed) repair one source geometry.

    Returns ``geometry=None`` for null/empty geometries. Raises ``GeometryError``
    for anything that cannot be handled; callers must not silently drop it.
    """
    if geojson_geometry is None:
        return NormalizedGeometry(None)
    try:
        geom = shape(geojson_geometry)
    except Exception as exc:  # malformed GeoJSON
        raise GeometryError(f"cannot parse geometry: {exc}") from exc
    if geom.is_empty:
        return NormalizedGeometry(None)
    geom = transform(geom)
    check_lonlat(geom, region)
    note = None
    if not geom.is_valid:
        reason = shapely.is_valid_reason(geom)
        repaired = shapely.make_valid(geom)
        note = f"make_valid: {reason}; {geom.geom_type} -> {repaired.geom_type}"
        if repaired.is_empty:
            raise GeometryError(f"repair produced empty geometry ({reason})")
        geom = repaired
    return NormalizedGeometry(geom, note)


def parse_query_geometry(
    geojson_geometry: dict, region: Region, max_vertices: int
) -> Polygon | MultiPolygon:
    """Validate a query polygon given as GeoJSON in WGS84 lon/lat. Never repairs."""
    if not isinstance(geojson_geometry, dict) or geojson_geometry.get("type") not in ("Polygon", "MultiPolygon"):
        raise GeometryError("query geometry must be a GeoJSON Polygon or MultiPolygon")
    try:
        geom = shape(geojson_geometry)
    except Exception as exc:
        raise GeometryError(f"cannot parse geometry: {exc}") from exc
    if geom.is_empty:
        raise GeometryError("query geometry is empty")
    if shapely.has_z(geom):
        geom = shapely.force_2d(geom)
    n = shapely.get_num_coordinates(geom)
    if n > max_vertices:
        raise GeometryError(f"query has {n} vertices; limit is {max_vertices}")
    check_lonlat(geom, region)
    # GEOS validity also rejects degenerate (zero-area) rings.
    if not geom.is_valid:
        raise GeometryError(f"invalid query geometry: {shapely.is_valid_reason(geom)}")
    return geom
