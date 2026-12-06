"""Cell-selection policy shared by index production and search.

Relation (see docs/decisions.md, D3-D5):

* Points: the H3 cell returned by ``latlng_to_cell`` (library tie-breaking).
* Lines, polygons and query polygons: every cell whose boundary polygon, drawn
  with straight edges in planar lon/lat, lies within ``epsilon_deg`` of the
  geometry (closed sets, so boundary contact counts).

H3 cell edges are great-circle arcs; straight lon/lat chords deviate from them.
``epsilon_deg`` absorbs that deviation so that a point assigned by H3 to cell C
is always within epsilon of C's planar polygon. The bound is only verified for
``SUPPORTED_RESOLUTIONS`` inside the supported region (tests/test_cells.py).

Candidates come from H3's experimental ``overlap`` containment mode plus a
one-cell ring; every candidate is then checked geometrically, so H3's mode is
only used to find candidates and never decides the final cover by itself.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import h3
import shapely
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPoint,
    MultiPolygon,
    Point,
    Polygon,
)
from shapely.geometry.base import BaseGeometry

INDEX_SCHEME = "h3"
METHOD_VERSION = "h3-v4-planar-lonlat-dwithin-v1"
SUPPORTED_RESOLUTIONS = range(7, 11)
DEFAULT_EPSILON_DEG = 1e-5


class UnsupportedGeometryError(ValueError):
    pass


@dataclass(frozen=True)
class CellPolicy:
    resolution: int
    epsilon_deg: float = DEFAULT_EPSILON_DEG

    def __post_init__(self) -> None:
        if self.resolution not in SUPPORTED_RESOLUTIONS:
            raise ValueError(
                f"H3 resolution {self.resolution} not supported; the epsilon bound is only "
                f"verified for {SUPPORTED_RESOLUTIONS.start}-{SUPPORTED_RESOLUTIONS.stop - 1}"
            )
        if not 0 < self.epsilon_deg < 1e-3:
            raise ValueError("epsilon_deg must be in (0, 1e-3)")

    def describe(self) -> dict:
        return {
            "index_scheme": INDEX_SCHEME,
            "resolution": self.resolution,
            "method_version": METHOD_VERSION,
            "epsilon_deg": self.epsilon_deg,
            "h3_version": h3.versions()["python"],
            "coordinate_convention": "WGS84 lon/lat (x=longitude, y=latitude), planar edges",
        }


def descendant_range(parent: str, res: int) -> tuple[str, str]:
    """Smallest and largest possible resolution-``res`` descendant ids of ``parent``.

    H3 ids store the resolution and then one 3-bit digit per level (coarse to fine);
    descendants share the parent's digits, so every resolution-``res`` descendant lies in
    [digits r+1..res = 0, digits r+1..res = 6] and no other resolution-``res`` cell does.
    Fixed-length lowercase hex ids sort like the integers, so this is a string range.
    """
    r = h3.get_resolution(parent)
    if not r <= res <= 15:
        raise ValueError(f"descendant resolution {res} must be >= parent resolution {r}")
    base = (h3.str_to_int(parent) & ~(0xF << 52)) | (res << 52)
    lo = hi = base
    for digit in range(r + 1, res + 1):
        shift = (15 - digit) * 3
        lo &= ~(7 << shift)
        hi = (hi & ~(7 << shift)) | (6 << shift)
    return h3.int_to_str(lo), h3.int_to_str(hi)


def cell_polygon(cell: str) -> Polygon:
    """Cell boundary as a shapely polygon in (lon, lat) order."""
    return Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(cell)])


def _ring_latlng(coords) -> list[tuple[float, float]]:
    return [(y, x) for x, y, *_ in list(coords)[:-1]]


def _to_h3shape(geom: Polygon | MultiPolygon) -> h3.H3Shape:
    def poly(p: Polygon) -> h3.LatLngPoly:
        return h3.LatLngPoly(_ring_latlng(p.exterior.coords), *[_ring_latlng(r.coords) for r in p.interiors])

    if isinstance(geom, Polygon):
        return poly(geom)
    return h3.LatLngMultiPoly(*[poly(p) for p in geom.geoms])


def _candidates(area: Polygon | MultiPolygon, seeds: Iterable[tuple[float, float]], res: int) -> set[str]:
    found = set(h3.h3shape_to_cells_experimental(_to_h3shape(area), res, "overlap"))
    found.update(h3.latlng_to_cell(lat, lng, res) for lng, lat in seeds)
    out: set[str] = set()
    for c in found:
        out.update(h3.grid_disk(c, 1))
    return out


def _filter_within(cells: set[str], geom: BaseGeometry, eps: float) -> set[str]:
    if not cells:
        return set()
    ordered = sorted(cells)
    polys = [cell_polygon(c) for c in ordered]
    shapely.prepare(geom)
    mask = shapely.dwithin(polys, geom, eps)
    return {c for c, keep in zip(ordered, mask) if keep}


def _cover_point(p: Point, res: int) -> set[str]:
    return {h3.latlng_to_cell(p.y, p.x, res)}


def _cover_line(line: LineString, policy: CellPolicy) -> set[str]:
    if line.length == 0:
        return _cover_point(Point(line.coords[0]), policy.resolution)
    area = line.buffer(policy.epsilon_deg, quad_segs=2)
    seeds = [(x, y) for x, y, *_ in line.coords]
    return _filter_within(_candidates(area, seeds, policy.resolution), line, policy.epsilon_deg)


def _cover_polygon(poly: Polygon, policy: CellPolicy) -> set[str]:
    seeds = [(x, y) for x, y, *_ in poly.exterior.coords]
    return _filter_within(_candidates(poly, seeds, policy.resolution), poly, policy.epsilon_deg)


def cover(geom: BaseGeometry, policy: CellPolicy) -> set[str]:
    """Cells occupied by ``geom`` (WGS84 lon/lat) under ``policy``.

    Multi-part geometries are covered part by part and unioned. Empty geometries
    yield an empty set; callers decide whether that is acceptable.
    """
    if geom.is_empty:
        return set()
    if isinstance(geom, Point):
        return _cover_point(geom, policy.resolution)
    if isinstance(geom, LineString):
        return _cover_line(geom, policy)
    if isinstance(geom, Polygon):
        return _cover_polygon(geom, policy)
    if isinstance(geom, (MultiPoint, MultiLineString, MultiPolygon, GeometryCollection)):
        out: set[str] = set()
        for part in geom.geoms:
            out |= cover(part, policy)
        return out
    raise UnsupportedGeometryError(f"unsupported geometry type {geom.geom_type}")
