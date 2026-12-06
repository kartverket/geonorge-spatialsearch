import json

import pytest

from geonorge_spatialsearch.acquisition import AcquisitionError, fetch_ogc_api_features, read_local_geojson

SCOPE = {"type": "full"}


def page(ids, next_href=None, matched=None):
    doc = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "id": i, "geometry": {"type": "Point", "coordinates": [10.4, 63.4]}} for i in ids],
        "links": [{"rel": "self", "href": "x"}],
    }
    if next_href:
        doc["links"].append({"rel": "next", "href": next_href})
    if matched is not None:
        doc["numberMatched"] = matched
    return doc


def fetcher(pages):
    calls = []

    def fetch(url):
        calls.append(url)
        result = pages[url]
        if isinstance(result, Exception):
            raise result
        return result

    fetch.calls = calls
    return fetch


BASE = "https://example.test/collections/c/items"


def test_follows_next_links_until_done():
    f = fetcher({BASE: page([1, 2], "items?offset=2", 5), BASE.rsplit("/", 1)[0] + "/items?offset=2": page([3, 4, 5], None, 5)})
    ex = fetch_ogc_api_features(BASE, f, scope=SCOPE)
    assert [fid for fid, _ in ex.features] == ["1", "2", "3", "4", "5"]
    assert ex.complete and ex.advertised_count == 5 and ex.provenance["pages"] == 2


def test_fetch_failure_midway_is_an_error_not_partial_data():
    f = fetcher({BASE: page([1, 2], "p2", 4), "https://example.test/collections/c/p2": TimeoutError("timed out")})
    with pytest.raises(AcquisitionError, match="after 2 features"):
        fetch_ogc_api_features(BASE, f, scope=SCOPE)


def test_premature_termination_detected_via_number_matched():
    f = fetcher({BASE: page([1, 2], None, 10)})
    with pytest.raises(AcquisitionError, match="numberMatched=10"):
        fetch_ogc_api_features(BASE, f, scope=SCOPE)


def test_pagination_loop_detected():
    f = fetcher({BASE: page([1], BASE)})
    with pytest.raises(AcquisitionError, match="loop"):
        fetch_ogc_api_features(BASE, f, scope=SCOPE)


def test_page_limit_with_remaining_pages_fails():
    f = fetcher({BASE: page([1], "p2"), "https://example.test/collections/c/p2": page([2], "p3")})
    with pytest.raises(AcquisitionError, match="page limit"):
        fetch_ogc_api_features(BASE, f, scope=SCOPE, max_pages=2)


def test_overlapping_pages_detected():
    f = fetcher({BASE: page([1, 2], "p2", 4), "https://example.test/collections/c/p2": page([2, 3], None, 4)})
    with pytest.raises(AcquisitionError, match="duplicate"):
        fetch_ogc_api_features(BASE, f, scope=SCOPE)


def test_local_geojson_crs_conflict(tmp_path):
    p = tmp_path / "a.geojson"
    p.write_text(json.dumps({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:25833"}}, "features": []}))
    assert read_local_geojson(p).crs == "EPSG:25833"
    with pytest.raises(AcquisitionError, match="conflicts"):
        read_local_geojson(p, crs="EPSG:25832")


def test_local_missing_file_is_error(tmp_path):
    with pytest.raises(AcquisitionError):
        read_local_geojson(tmp_path / "missing.geojson")
