"""Correctness tests for the shared cell-selection policy."""

import math
import random

import h3
import pytest
from shapely.geometry import LineString, MultiPoint, MultiPolygon, Point, Polygon, box

from conftest import RES, brute_force_cells, cells_at_vertex
from geonorge_spatialsearch.cells import SUPPORTED_RESOLUTIONS, CellPolicy, cell_polygon, cover

LON0, LAT0 = 10.40, 63.43


def center(cell):
    lat, lng = h3.cell_to_latlng(cell)
    return lng, lat


def gc_midpoint(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    v = [
        math.cos(la1) * math.cos(lo1) + math.cos(la2) * math.cos(lo2),
        math.cos(la1) * math.sin(lo1) + math.cos(la2) * math.sin(lo2),
        math.sin(la1) + math.sin(la2),
    ]
    n = math.sqrt(sum(x * x for x in v))
    return math.degrees(math.asin(v[2] / n)), math.degrees(math.atan2(v[1], v[0]))


@pytest.mark.parametrize("res", list(SUPPORTED_RESOLUTIONS))
def test_epsilon_bounds_great_circle_vs_planar_edges(res):
    """H3 edges are great-circle arcs; we draw planar lon/lat chords. Epsilon must
    exceed the arc-chord deviation in the supported region (with 2x margin)."""
    eps = CellPolicy(res).epsilon_deg
    worst = 0.0
    for lat in range(55, 83, 3):
        for lng in range(-10, 36, 9):
            for c in h3.grid_disk(h3.latlng_to_cell(lat, lng, res), 1):
                b = h3.cell_to_boundary(c)
                for i in range(len(b)):
                    m = gc_midpoint(b[i], b[(i + 1) % len(b)])
                    chord = LineString([(b[i][1], b[i][0]), (b[(i + 1) % len(b)][1], b[(i + 1) % len(b)][0])])
                    worst = max(worst, chord.distance(Point(m[1], m[0])))
    assert worst < eps / 2, worst


def test_unsupported_resolution_rejected():
    with pytest.raises(ValueError):
        CellPolicy(5)


def test_point_and_multipoint(policy):
    p = Point(LON0, LAT0)
    assert cover(p, policy) == {h3.latlng_to_cell(LAT0, LON0, RES)}
    mp = MultiPoint([(LON0, LAT0), (LON0 + 0.1, LAT0 + 0.05), (LON0, LAT0)])
    assert cover(mp, policy) == {h3.latlng_to_cell(LAT0, LON0, RES), h3.latlng_to_cell(LAT0 + 0.05, LON0 + 0.1, RES)}


@pytest.mark.parametrize("res", [7, 8])
def test_boundary_point_found_by_query_touching_from_neighbour(res):
    """A point on a cell vertex/edge is assigned to one cell by H3. A query polygon
    lying in a *different* adjacent cell and only touching the point must still
    include the assigned cell. Great-circle edge midpoints lie on the true H3 edge
    but off the planar chord, which exercises the epsilon tolerance."""
    policy = CellPolicy(res)
    random.seed(7)
    checked = 0
    for _ in range(25):
        c = h3.latlng_to_cell(random.uniform(58, 80), random.uniform(0, 30), res)
        b = h3.cell_to_boundary(c)
        for vi in range(len(b)):
            v, sharing = cells_at_vertex(c, vi)
            mlat, mlng = gc_midpoint(b[vi], b[(vi + 1) % len(b)])
            for pt in (v, (mlng, mlat)):
                assigned = h3.latlng_to_cell(pt[1], pt[0], res)
                for other in set(h3.grid_disk(c, 1)):
                    if other == assigned or cell_polygon(other).distance(Point(pt)) > 1e-5:
                        continue
                    cx, cy = center(other)
                    dx, dy = (cx - pt[0]) * 0.3, (cy - pt[1]) * 0.3
                    tri = Polygon([pt, (pt[0] + dx - dy * 0.2, pt[1] + dy + dx * 0.2), (pt[0] + dx + dy * 0.2, pt[1] + dy - dx * 0.2)])
                    assert assigned in cover(tri, policy)
                    checked += 1
    assert checked > 100


def test_small_polygon_without_cell_center(policy):
    c = h3.latlng_to_cell(LAT0, LON0, RES)
    (vx, vy), sharing = cells_at_vertex(c, 0)
    r = 1e-4
    tri = Polygon([(vx + r * math.cos(a), vy + r * math.sin(a)) for a in (0.3, 2.4, 4.5)])
    assert h3.h3shape_to_cells(h3.LatLngPoly([(y, x) for x, y in tri.exterior.coords[:-1]]), RES) == []
    assert cover(tri, policy) == sharing == brute_force_cells(tri)


def test_polygon_with_hole_and_multipart(policy):
    outer = box(LON0, LAT0, LON0 + 0.12, LAT0 + 0.06)
    hole = box(LON0 + 0.03, LAT0 + 0.015, LON0 + 0.09, LAT0 + 0.045)
    poly = Polygon(outer.exterior.coords, [hole.exterior.coords])
    far = box(LON0 + 0.3, LAT0, LON0 + 0.31, LAT0 + 0.005)
    multi = MultiPolygon([poly, far])
    got = cover(multi, policy)
    assert got == brute_force_cells(multi, eps=policy.epsilon_deg)
    assert brute_force_cells(multi) <= got
    assert h3.latlng_to_cell(LAT0 + 0.03, LON0 + 0.06, RES) not in got  # inside the hole
    assert h3.latlng_to_cell(LAT0 + 0.0025, LON0 + 0.305, RES) in got  # second part
    assert h3.latlng_to_cell(LAT0 + 0.03, LON0 + 0.2, RES) not in got  # between parts


def test_line_crossing_cells_without_vertices_inside(policy):
    a = h3.latlng_to_cell(LAT0, LON0, RES)
    b = sorted(h3.grid_ring(a, 6))[0]
    line = LineString([center(a), center(b)])
    got = cover(line, policy)
    ref = brute_force_cells(line)
    assert ref <= got
    vertex_only = {a, b}
    assert len(ref - vertex_only) >= 5
    assert got == brute_force_cells(line, eps=policy.epsilon_deg)


def test_line_through_cell_vertex_includes_all_touching_cells(policy):
    c = h3.latlng_to_cell(LAT0, LON0, RES)
    (vx, vy), sharing = cells_at_vertex(c, 2)
    cx, cy = center(c)
    line = LineString([(cx, cy), (2 * vx - cx, 2 * vy - cy)])  # straight through the vertex
    assert sharing <= cover(line, policy)


def test_short_segments(policy):
    c = h3.latlng_to_cell(LAT0, LON0, RES)
    cx, cy = center(c)
    assert cover(LineString([(cx, cy), (cx + 1e-6, cy)]), policy) == {c}
    assert cover(LineString([(cx, cy), (cx, cy)]), policy) == {c}  # degenerate
    b = h3.cell_to_boundary(c)
    mx, my = (b[0][1] + b[1][1]) / 2, (b[0][0] + b[1][0]) / 2
    ox, oy = mx - cx, my - cy
    seg = LineString([(mx - ox * 0.01, my - oy * 0.01), (mx + ox * 0.01, my + oy * 0.01)])
    got = cover(seg, policy)
    assert len(got) == 2 and c in got
    assert brute_force_cells(seg) <= got


def test_random_lines_and_polygons_match_brute_force(policy):
    random.seed(42)
    for _ in range(40):
        x, y = LON0 + random.uniform(-2, 2), LAT0 + random.uniform(-2, 2)
        s = random.choice([0.0005, 0.005, 0.03])
        pts = [(x + random.uniform(-s, s), y + random.uniform(-s, s)) for _ in range(4)]
        line = LineString(pts)
        assert brute_force_cells(line) <= cover(line, policy) == brute_force_cells(line, eps=policy.epsilon_deg)
        poly = Polygon(pts[:3])
        if poly.is_valid and poly.area > 0:
            assert brute_force_cells(poly) <= cover(poly, policy) == brute_force_cells(poly, eps=policy.epsilon_deg)


def test_duplicate_and_overlapping_features_union_once(policy):
    p = box(LON0, LAT0, LON0 + 0.01, LAT0 + 0.01)
    cells = cover(p, policy) | cover(p, policy) | cover(Point(LON0 + 0.005, LAT0 + 0.005), policy)
    assert cells == cover(p, policy)


@pytest.mark.parametrize("parent_res", [0, 4, 6, 7])
def test_descendant_range_contains_exactly_the_descendants(parent_res):
    from geonorge_spatialsearch.cells import descendant_range

    random.seed(parent_res)
    seeds = [h3.latlng_to_cell(random.uniform(55, 80), random.uniform(-10, 35), RES) for _ in range(40)]
    seeds += [h3.cell_to_center_child(p, RES) for p in h3.get_pentagons(parent_res)[:3]]  # pentagon parents
    for c in seeds:
        parent = h3.cell_to_parent(c, parent_res)
        lo, hi = descendant_range(parent, RES)
        assert lo <= c <= hi
        if parent_res >= 4:
            assert all(lo <= ch <= hi for ch in h3.cell_to_children(parent, RES))
        for n in h3.grid_disk(c, 3):
            assert (lo <= n <= hi) == (h3.cell_to_parent(n, parent_res) == parent)
    with pytest.raises(ValueError):
        descendant_range(h3.latlng_to_cell(LAT0, LON0, 9), RES)
