import pytest
from shapely.geometry import Point

from geonorge_spatialsearch.geometry import (
    GeometryError,
    Region,
    SourceTransform,
    normalize_source_geometry,
    parse_query_geometry,
)

REGION = Region()
TRONDHEIM = (10.40, 63.43)


def test_crs84_is_identity():
    g = normalize_source_geometry({"type": "Point", "coordinates": list(TRONDHEIM)}, SourceTransform("OGC:CRS84"), REGION)
    assert g.geometry.equals(Point(TRONDHEIM))


def test_epsg4326_authority_axis_order_is_swapped():
    lat_lon = {"type": "Point", "coordinates": [TRONDHEIM[1], TRONDHEIM[0]]}
    g = normalize_source_geometry(lat_lon, SourceTransform("EPSG:4326", "authority"), REGION)
    assert g.geometry.x == pytest.approx(TRONDHEIM[0]) and g.geometry.y == pytest.approx(TRONDHEIM[1])


def test_swapped_axes_declared_as_xy_are_rejected_not_indexed():
    lat_lon = {"type": "Point", "coordinates": [TRONDHEIM[1], TRONDHEIM[0]]}
    with pytest.raises(GeometryError, match="outside supported region"):
        normalize_source_geometry(lat_lon, SourceTransform("EPSG:4326", "xy"), REGION)


def test_projected_crs_utm33():
    # On the UTM 33N central meridian (15 deg E) easting is exactly 500 000 m.
    g = normalize_source_geometry({"type": "Point", "coordinates": [500000, 7000000]}, SourceTransform("EPSG:25833"), REGION)
    assert g.geometry.x == pytest.approx(15.0, abs=1e-9)
    assert 63 < g.geometry.y < 63.2
    # Projected CRS axis order is east/north, so "authority" must not swap.
    g2 = normalize_source_geometry({"type": "Point", "coordinates": [500000, 7000000]}, SourceTransform("EPSG:25833", "authority"), REGION)
    assert g2.geometry.equals(g.geometry)


def test_unknown_crs_is_not_assumed_wgs84():
    with pytest.raises(GeometryError):
        SourceTransform("")


def test_null_and_empty_geometry_reported_as_none():
    t = SourceTransform("OGC:CRS84")
    assert normalize_source_geometry(None, t, REGION).geometry is None
    assert normalize_source_geometry({"type": "MultiPoint", "coordinates": []}, t, REGION).geometry is None


def test_invalid_polygon_repair_is_logged():
    bowtie = {"type": "Polygon", "coordinates": [[[10, 63], [10.1, 63.1], [10.1, 63], [10, 63.1], [10, 63]]]}
    g = normalize_source_geometry(bowtie, SourceTransform("OGC:CRS84"), REGION)
    assert g.geometry.is_valid
    assert "Self-intersection" in g.repair_note and "Polygon ->" in g.repair_note


def query(coords, type_="Polygon"):
    return {"type": type_, "coordinates": coords}


SQUARE = [[[10.39, 63.42], [10.42, 63.42], [10.42, 63.44], [10.39, 63.44], [10.39, 63.42]]]


def test_query_valid_and_3d_positions():
    assert parse_query_geometry(query(SQUARE), REGION, 100).area > 0
    sq3 = [[[x, y, 5.0] for x, y in SQUARE[0]]]
    assert not parse_query_geometry(query(sq3), REGION, 100).has_z


@pytest.mark.parametrize(
    "geom, msg",
    [
        (query([[[y, x] for x, y in SQUARE[0]]]), "outside supported region"),  # lat/lon swapped
        (query([[[10, 63], [10.1, 63.1], [10.1, 63], [10, 63.1], [10, 63]]]), "invalid query geometry"),
        ({"type": "Point", "coordinates": [10.4, 63.4]}, "Polygon or MultiPolygon"),
        (query([[[10, 63], [10.1, 63], [10.2, 63], [10, 63]]]), "invalid query geometry"),  # zero area
        (query([[[170, 63], [190, 63], [190, 64], [170, 63]]]), "outside lon/lat range"),
    ],
)
def test_query_rejections(geom, msg):
    with pytest.raises(GeometryError, match=msg):
        parse_query_geometry(geom, REGION, 100)


def test_query_vertex_limit():
    with pytest.raises(GeometryError, match="vertices"):
        parse_query_geometry(query(SQUARE), REGION, 4)
