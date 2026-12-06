import h3
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Point, Polygon, box, mapping

from geonorge_spatialsearch.api import create_app
from geonorge_spatialsearch.acquisition import AcquisitionError
from geonorge_spatialsearch.config import SearchLimits
from geonorge_spatialsearch.indexer import refresh_dataset

LON0, LAT0 = 10.40, 63.42  # fixture origin (scripts/make_synthetic_fixtures.py)
U = "00000000-0000-4000-8000-00000000000{}".format
POINTS, LINES, POLYS, EMPTY, BOUNDED, MISSING = (U(i) for i in range(1, 7))


@pytest.fixture
def indexed(store, config):
    outcomes = {d.uuid: refresh_dataset(store, d, config).status for d in config.datasets}
    assert outcomes == {POINTS: "succeeded", LINES: "succeeded", POLYS: "succeeded", EMPTY: "succeeded", BOUNDED: "succeeded", MISSING: "failed"}
    return store


@pytest.fixture
def client(indexed, config):
    return TestClient(create_app(indexed, config.region, config.limits))


def post(client, geom, **kw):
    return client.post("/search", json={"geometry": mapping(geom) if not isinstance(geom, dict) else geom, **kw})


def ids(items):
    return [i["uuid"] for i in items]


def test_search_classifies_candidates_no_match_and_unknown(client):
    r = post(client, box(LON0 - 0.02, LAT0 - 0.01, LON0 + 0.06, LAT0 + 0.03), include_query_cells=True)
    assert r.status_code == 200
    body = r.json()
    assert body["index"]["resolution"] == 8 and body["index"]["index_scheme"] == "h3"
    assert set(ids(body["candidates"])) == {POINTS, LINES}
    assert ids(body["no_cell_match"]) == [POLYS, EMPTY, BOUNDED]
    assert ids(body["unknown"]) == [MISSING] and "failed" in body["unknown"][0]["reason"]
    assert body["query"]["cell_count"] == len(body["query"]["cells"])
    for c in body["candidates"]:
        assert 0 < c["matching_cell_fraction"] <= 1 and "matching_cells" not in c
    counts = [c["matching_cell_count"] for c in body["candidates"]]
    assert counts == sorted(counts, reverse=True)
    assert post(client, box(LON0 - 0.02, LAT0 - 0.01, LON0 + 0.06, LAT0 + 0.03), include_query_cells=True).json() == body


def test_boundary_contact_is_candidate(client):
    # Touches the east edge of the first MultiPolygon part [LON0-0.1, LON0-0.08] from outside.
    touching = box(LON0 - 0.08, LAT0 + 0.002, LON0 - 0.07, LAT0 + 0.008)
    body = post(client, touching).json()
    assert POLYS in ids(body["candidates"])


def test_polygon_hole_is_not_a_candidate(client):
    inside_hole = box(LON0 + 0.05, LAT0 + 0.105, LON0 + 0.07, LAT0 + 0.115)
    body = post(client, inside_hole).json()
    assert POLYS in ids(body["no_cell_match"])


def test_shared_cell_false_positive_is_reported_as_candidate(client):
    """Documented limitation: a query in the same cell as a feature, but not
    intersecting it, still yields a candidate."""
    feature = Point(LON0, LAT0)  # fixture point p00 (round-tripped through UTM)
    c = h3.latlng_to_cell(LAT0, LON0, 8)
    lat, lng = h3.cell_to_boundary(c)[0]
    clat, clng = h3.cell_to_latlng(c)
    qx, qy = lng + 0.15 * (clng - lng), lat + 0.15 * (clat - lat)
    tri = Polygon([(qx, qy), (qx + 1e-4, qy), (qx, qy + 1e-4)])
    assert not tri.intersects(feature.buffer(1e-4))
    body = post(client, tri, include_matching_cells=True).json()
    cand = next(x for x in body["candidates"] if x["uuid"] == POINTS)
    assert cand["matching_cells"] == [c]


def test_outside_scope_query_is_unknown_not_no_match(client):
    # BOUNDED has scope bbox [10.3, 63.4, 10.6, 63.5] and one point at (10.45, 63.47).
    partly_outside = box(10.55, 63.41, 10.65, 63.43)
    body = post(client, partly_outside).json()
    u = next(x for x in body["unknown"] if x["uuid"] == BOUNDED)
    assert "partial" in u["reason"]
    within = box(10.50, 63.41, 10.55, 63.43)
    assert BOUNDED in ids(post(client, within).json()["no_cell_match"])
    hit = post(client, box(10.44, 63.46, 10.46, 63.48)).json()
    assert BOUNDED in ids(hit["candidates"])  # axis-order fixture point found at its true location


def test_empty_result_still_lists_unindexed_datasets(client):
    bergen = box(5.30, 60.38, 5.34, 60.40)
    body = post(client, bergen).json()
    assert body["candidates"] == []
    assert set(ids(body["unknown"])) == {BOUNDED, MISSING}
    assert body["search_universe"] == {"registry_dataset_count": 6, "evaluated_dataset_count": 4, "unknown_dataset_count": 2}
    assert any("not a search of all Geonorge" in n for n in body["notes"])


@pytest.mark.parametrize(
    "geom",
    [
        {"type": "Polygon", "coordinates": [[[63.42, 10.40], [63.44, 10.40], [63.44, 10.42], [63.42, 10.40]]]},  # lat/lon
        {"type": "Polygon", "coordinates": [[[10, 63], [10.1, 63.1], [10.1, 63], [10, 63.1], [10, 63]]]},  # bowtie
        {"type": "Point", "coordinates": [10.4, 63.4]},
        {"type": "Polygon", "coordinates": [[[200, 63], [201, 63], [201, 64], [200, 63]]]},
    ],
)
def test_invalid_queries_rejected(client, geom):
    assert client.post("/search", json={"geometry": geom}).status_code == 422


def test_oversized_query_rejected(indexed, config):
    small = TestClient(create_app(indexed, config.region, SearchLimits(max_query_cells=50)))
    r = post(small, box(10.0, 63.0, 11.0, 64.0))
    assert r.status_code == 422 and "cells" in r.json()["detail"]
    r = post(small, box(LON0, LAT0, LON0 + 0.8, LAT0 + 0.0005))  # thin strip: small area, many cells
    assert r.status_code == 422 and "covers" in r.json()["detail"]


def test_failed_refresh_keeps_candidates_with_warning(indexed, config, client):
    out = refresh_dataset(indexed, config.dataset(LINES), config, acquire_fn=lambda _: (_ for _ in ()).throw(AcquisitionError("WFS timeout")))
    assert out.status == "failed"
    body = post(client, box(LON0 - 0.02, LAT0 - 0.01, LON0 + 0.06, LAT0 + 0.03)).json()
    lines = next(x for x in body["candidates"] if x["uuid"] == LINES)
    assert lines["latest_attempt_status"] == "failed"
    assert any("WFS timeout" in w for w in lines["warnings"])


def test_datasets_endpoint_includes_non_indexed(client):
    body = client.get("/datasets").json()
    by = {d["uuid"]: d for d in body["datasets"]}
    assert len(by) == 6
    assert by[MISSING]["active_snapshot"] is None and by[MISSING]["latest_attempt"]["status"] == "failed"
    assert by[EMPTY]["active_snapshot"]["cell_count"] == 0
    assert by[POINTS]["active_snapshot"]["provenance"]["crs"] == "EPSG:25833"


def test_openapi_describes_tool_operation(client):
    spec = client.get("/openapi.json").json()
    assert spec["paths"]["/search"]["post"]["operationId"] == "search_datasets_by_polygon"


def test_viewport_cells_counts_datasets_per_cell(client):
    cell = h3.latlng_to_cell(LAT0, LON0, 8)  # fixture point p00 lies on the synthetic line
    body = client.get("/cells", params={"bbox": f"{LON0 - 0.01},{LAT0 - 0.01},{LON0 + 0.01},{LAT0 + 0.01}"}).json()
    by = {c["cell"]: c["datasets"] for c in body["cells"]}
    assert by[cell] == [POINTS, LINES]
    assert body["resolution"] == 8 and body["view_cell_count"] >= len(by)
    outside = client.get("/cells", params={"bbox": "40,10,41,11"}).json()  # outside the supported region
    assert outside["cells"] == [] and outside["bbox"] is None


@pytest.mark.parametrize("bbox", ["1,2,3", "10.5,63,10.4,64", "0,55,35,82"])  # malformed, inverted, too large
def test_viewport_cells_rejections(client, bbox):
    assert client.get("/cells", params={"bbox": bbox}).status_code == 422


def test_cell_info_classifies_every_dataset(client):
    cell = h3.latlng_to_cell(LAT0, LON0, 8)
    body = client.get(f"/cells/{cell}").json()
    status = {d["uuid"]: d["status"] for d in body["datasets"]}
    assert status == {POINTS: "occupied", LINES: "occupied", POLYS: "not_occupied", EMPTY: "not_occupied",
                      BOUNDED: "not_occupied", MISSING: "unknown"}
    assert body["occupied_count"] == 2
    bergen = client.get(f"/cells/{h3.latlng_to_cell(60.39, 5.32, 8)}").json()
    assert {d["uuid"]: d["status"] for d in bergen["datasets"]}[BOUNDED] == "unknown"  # outside its bbox scope


def test_cell_info_rejects_invalid_and_wrong_resolution(client):
    assert client.get("/cells/not-a-cell").status_code == 422
    r = client.get(f"/cells/{h3.latlng_to_cell(LAT0, LON0, 9)}")
    assert r.status_code == 422 and "resolution" in r.json()["detail"]


@pytest.mark.parametrize("res", [4, 5, 6, 7])
def test_aggregated_viewport_matches_cell_to_parent_rollup(client, indexed, res):
    import sqlite3

    bbox = (10.2, 63.35, 10.8, 63.6)
    body = client.get("/cells", params={"bbox": ",".join(map(str, bbox)), "resolution": res}).json()
    assert body["aggregated"] and body["resolution"] == res and body["index_resolution"] == 8
    view = set(h3.h3shape_to_cells_experimental(
        h3.LatLngPoly([(bbox[1], bbox[0]), (bbox[1], bbox[2]), (bbox[3], bbox[2]), (bbox[3], bbox[0])]), res, "overlap"))
    with sqlite3.connect(indexed.path) as con:
        rows = con.execute("SELECT d.uuid, o.cell_id FROM occupancy o JOIN datasets d ON d.active_snapshot_id = o.snapshot_id").fetchall()
    expected: dict[str, set[str]] = {}
    for uuid, cell in rows:
        p = h3.cell_to_parent(cell, res)
        if p in view:
            expected.setdefault(p, set()).add(uuid)
    assert {c["cell"]: set(c["datasets"]) for c in body["cells"]} == expected
    assert expected  # the fixtures are inside this bbox


def test_aggregated_cell_info_uses_descendants_for_scope(client):
    from shapely.geometry import box as sbox

    bounded = sbox(10.3, 63.4, 10.6, 63.5)  # BOUNDED dataset scope
    for res in (4, 6, 7):
        cell = h3.latlng_to_cell(LAT0, LON0, res)
        body = client.get(f"/cells/{cell}").json()
        status = {d["uuid"]: d for d in body["datasets"]}
        assert body["aggregated"] and status[POINTS]["status"] == "occupied" and status[POINTS]["occupied_index_cells"] >= 1
        inside = all(bounded.contains(cell_polygon_of(ch)) for ch in h3.cell_to_children(cell, 8))
        assert status[BOUNDED]["status"] == ("not_occupied" if inside else "unknown")
    assert client.get(f"/cells/{h3.latlng_to_cell(LAT0, LON0, 3)}").status_code == 422  # coarser than index - 4


def cell_polygon_of(cell):
    return Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(cell)])


def test_display_resolution_out_of_range_rejected(client):
    for res in (3, 9):
        assert client.get("/cells", params={"bbox": "10.3,63.4,10.5,63.5", "resolution": res}).status_code == 422
