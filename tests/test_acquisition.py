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


def test_multi_collection_bbox_and_id_prefix():
    from urllib.parse import parse_qs, urlparse

    from geonorge_spatialsearch.acquisition import acquire_ogc_api_features

    calls = []

    def fetch(url):
        calls.append(url)
        return page([1, 2], None, 2)  # same ids in both collections

    scope = {"type": "bbox", "bbox": [10.2, 63.35, 10.6, 63.48]}
    acq = {"url": "https://example.test/api/", "collections": ["a", "b"], "page_size": 500, "bbox_pad_deg": 0.01}
    ex = acquire_ogc_api_features(acq, scope, fetch)
    assert [fid for fid, _ in ex.features] == ["a/1", "a/2", "b/1", "b/2"]
    assert ex.scope == scope and ex.advertised_count == 4
    q = parse_qs(urlparse(calls[0]).query)
    assert urlparse(calls[0]).path == "/api/collections/a/items"
    assert q["bbox"] == ["10.190000,63.340000,10.610000,63.490000"] and q["limit"] == ["500"]


def test_collections_allowlist_required():
    from geonorge_spatialsearch.acquisition import acquire_ogc_api_features

    with pytest.raises(AcquisitionError, match="allowlist"):
        acquire_ogc_api_features({"url": "https://example.test"}, {"type": "full"}, lambda u: pytest.fail())


def test_missing_number_matched_is_warned():
    ex = fetch_ogc_api_features(BASE, fetcher({BASE: page([1])}), scope=SCOPE)
    assert ex.advertised_count is None and "numberMatched" in ex.warnings[0]


@pytest.fixture
def http_server():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    responses = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, headers, body = responses[self.path]
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", responses
    srv.shutdown()


def test_http_get_json_checks_content_crs(http_server):
    from geonorge_spatialsearch.acquisition import http_get_json

    base, responses = http_server
    body = json.dumps(page([1])).encode()
    geo = {"Content-Type": "application/geo+json"}
    responses["/ok"] = (200, {**geo, "Content-Crs": "<http://www.opengis.net/def/crs/OGC/1.3/CRS84>"}, body)
    responses["/utm"] = (200, {**geo, "Content-Crs": "<http://www.opengis.net/def/crs/EPSG/0/25833>"}, body)
    responses["/html"] = (200, {"Content-Type": "text/html"}, b"<html/>")
    responses["/err"] = (503, geo, b"{}")
    assert http_get_json(base + "/ok")["type"] == "FeatureCollection"
    with pytest.raises(AcquisitionError, match="Content-Crs"):
        http_get_json(base + "/utm")
    with pytest.raises(AcquisitionError, match="Content-Type"):
        http_get_json(base + "/html")
    with pytest.raises(AcquisitionError, match="503"):
        http_get_json(base + "/err")
