import json

import shapely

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


# --- WFS 2.0 (GML 3.2 parsed by GDAL) -------------------------------------------------

APP = "http://example.test/app"
WFS_URL = "https://wfs.example.test/wfs"


def wfs_doc(n_lines: int, matched="unknown", returned="0") -> bytes:
    members = "".join(
        f"""<wfs:member><app:Rute gml:id="rute.{i}"><app:senterlinje>
<gml:LineString gml:id="rute.{i}.g" srsName="urn:ogc:def:crs:EPSG::25833">
<gml:posList>{270000 + i * 10} 7040000 {270000 + i * 10} 7040500</gml:posList></gml:LineString>
</app:senterlinje></app:Rute></wfs:member>"""
        for i in range(n_lines)
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2"
 xmlns:app="{APP}" timeStamp="2026-12-06T01:00:00Z" numberMatched="{matched}" numberReturned="{returned}">{members}
</wfs:FeatureCollection>""".encode()


def hits_doc(n) -> bytes:
    return wfs_doc(0, matched=str(n))


def wfs_fetcher(hits_seq, n_members):
    """hits_seq: numberMatched values returned by successive hits requests."""
    calls = []
    hits = iter(hits_seq)

    def fetch(url):
        calls.append(url)
        if "resultType=hits" in url:
            return hits_doc(next(hits))
        return wfs_doc(n_members)

    fetch.calls = calls
    return fetch


WFS_ACQ = {
    "url": WFS_URL,
    "namespaces": {"app": APP},
    "type_names": ["app:Rute"],
    "srs_name": "urn:ogc:def:crs:EPSG::25833",
    "bbox_crs": "urn:ogc:def:crs:EPSG::4258",
    "bbox_pad_deg": 0.0,
}
WFS_SCOPE = {"type": "bbox", "bbox": [10.2, 63.35, 10.6, 63.48]}


def test_wfs_reads_gml_and_checks_counts():
    from urllib.parse import parse_qs, urlparse

    from geonorge_spatialsearch.acquisition import acquire_wfs
    from geonorge_spatialsearch.geometry import Region, SourceTransform, normalize_source_geometry

    f = wfs_fetcher([3, 3], 3)
    ex = acquire_wfs(WFS_ACQ, WFS_SCOPE, f)
    assert [fid for fid, _ in ex.features] == ["app:Rute/rute.0", "app:Rute/rute.1", "app:Rute/rute.2"]
    assert ex.part_counts == {"app:Rute": 3} and ex.axis_order == "authority"
    q = parse_qs(urlparse(f.calls[1]).query)
    assert q["bbox"] == ["63.350000,10.200000,63.480000,10.600000,urn:ogc:def:crs:EPSG::4258"]  # lat/lon for 4258
    assert q["srsName"] == ["urn:ogc:def:crs:EPSG::25833"] and q["namespaces"] == [f"xmlns(app={APP})"]
    g = normalize_source_geometry(ex.features[0][1], SourceTransform(ex.crs, ex.axis_order), Region()).geometry
    assert g.geom_type == "LineString" and 10 < g.coords[0][0] < 11 and 63 < g.coords[0][1] < 64  # east/north -> lon/lat


@pytest.mark.parametrize(
    "hits, members, msg",
    [
        (["unknown"], 0, "cannot be verified"),
        ([3, 3], 2, "hits=3, wfs:member=2"),
        ([3, 4], 3, "changed from 3 to 4"),
    ],
)
def test_wfs_incomplete_extractions_fail(hits, members, msg):
    from geonorge_spatialsearch.acquisition import acquire_wfs

    def fetch(url, seq=iter(hits)):
        if "resultType=hits" in url:
            v = next(seq)
            return wfs_doc(0, matched=str(v))
        return wfs_doc(members)

    with pytest.raises(AcquisitionError, match=msg):
        acquire_wfs(WFS_ACQ, WFS_SCOPE, fetch)


def test_wfs_exception_report_is_error():
    from geonorge_spatialsearch.acquisition import acquire_wfs

    report = b"""<ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/1.1" version="2.0.0">
<ows:Exception exceptionCode="InvalidParameterValue"><ows:ExceptionText>Unknown type</ows:ExceptionText></ows:Exception>
</ows:ExceptionReport>"""
    with pytest.raises(AcquisitionError, match="Unknown type"):
        acquire_wfs(WFS_ACQ, WFS_SCOPE, lambda url: report)


# --- Geonorge Download API -------------------------------------------------------------

UUID_DL = "11111111-2222-4333-8444-555555555555"
CAPS = "https://dl.example.test/api/capabilities/"


def gml_points(n, srs="urn:ogc:def:crs:EPSG::25833") -> bytes:
    members = "".join(
        f"""<gml:featureMember><app:Stasjon gml:id="s{i}"><app:posisjon>
<gml:Point gml:id="s{i}-0" srsName="{srs}" srsDimension="2"><gml:pos>{270000 + i} 7040000</gml:pos></gml:Point>
</app:posisjon></app:Stasjon></gml:featureMember>"""
        for i in range(n)
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<gml:FeatureCollection xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:app="http://example.test/app" gml:id="fc">
{members}</gml:FeatureCollection>""".encode()


def zipped(files: dict[str, bytes]) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def dl_client(statuses=("ReadyForDownload",), archive=None, areas=None, files_in_order=True):
    from geonorge_spatialsearch.acquisition import HttpClient

    rel = "http://rel.geonorge.no/download/"
    calls = {"post": [], "sleep": 0}
    status_iter = iter(statuses)

    def order_doc():
        f = {"fileId": "f1", "area": "0000", "projection": "25833", "format": "GML", "status": next(status_iter),
             "name": "Test_0000_Norge_25833_GML.zip", "downloadUrl": "https://dl.example.test/file/f1"}
        return {"referenceNumber": "ref-1", "files": [f] if files_in_order else [],
                "_links": [{"rel": "self", "href": "https://dl.example.test/api/order/ref-1"}]}

    def get_json(url):
        if url == CAPS + UUID_DL:
            return {"_links": [{"rel": rel + "area", "href": "https://dl.example.test/api/area"},
                               {"rel": rel + "order", "href": "https://dl.example.test/api/order"}]}
        if url.endswith("/api/area"):
            return areas if areas is not None else [
                {"type": "landsdekkende", "code": "0000", "projections": [{"code": "25833", "formats": [{"name": "GML"}]}]}]
        if url.endswith("/api/order/ref-1"):
            return order_doc()
        raise AssertionError(url)

    def post_json(url, body):
        calls["post"].append(body)
        return order_doc()

    def get_file(url):
        return archive if archive is not None else zipped({"data.gml": gml_points(3)}), {"last-modified": "Sat, 05 Dec 2026 01:19:01 GMT", "etag": '"x"'}

    def sleep(s):
        calls["sleep"] += 1

    return HttpClient(get_json, post_json, get_file, sleep), calls


DL_ACQ = {"capabilities_url": CAPS, "area": {"type": "landsdekkende", "code": "0000"}, "projection": 25833, "format": "GML"}


def test_download_api_orders_and_reads_national_file():
    from geonorge_spatialsearch.acquisition import acquire_geonorge_download

    http, calls = dl_client()
    ex = acquire_geonorge_download(DL_ACQ, {"type": "full"}, UUID_DL, http)
    assert [fid for fid, _ in ex.features] == ["data.gml/s0", "data.gml/s1", "data.gml/s2"]
    assert ex.crs == "EPSG:25833" and ex.part_counts == {"Stasjon": 3}  # per GML layer
    line = calls["post"][0]["orderLines"][0]
    assert line["metadataUuid"] == UUID_DL and line["projections"] == [{"code": "25833"}] and line["formats"] == [{"name": "GML"}]
    assert ex.provenance["source_updated_at"] == "2026-12-05T01:19:01+00:00"
    assert ex.provenance["files"][0]["sha256"]


def test_download_api_polls_until_ready():
    from geonorge_spatialsearch.acquisition import acquire_geonorge_download

    http, calls = dl_client(statuses=("WaitingForProcessing", "WaitingForProcessing", "ReadyForDownload"))
    assert len(acquire_geonorge_download(DL_ACQ, {"type": "full"}, UUID_DL, http).features) == 3
    assert calls["sleep"] == 2


@pytest.mark.parametrize(
    "kwargs, acq, msg",
    [
        ({"areas": [{"type": "landsdekkende", "code": "0000", "projections": [{"code": "25832", "formats": [{"name": "GML"}]}]}]}, {}, "not offered"),
        ({"files_in_order": False}, {}, "no matching files"),
        ({"statuses": ("WaitingForProcessing",) * 5}, {"max_polls": 3}, "not ready"),
        ({"archive": zipped({"readme.txt": b"x"})}, {}, "no .gml file"),
        ({"archive": zipped({"a.gml": gml_points(2, "urn:ogc:def:crs:EPSG::25832")})}, {}, "differs from ordered"),
        ({}, {"area": {"type": "kommune", "code": "5001"}}, "only national files"),
    ],
)
def test_download_api_failures(kwargs, acq, msg):
    from geonorge_spatialsearch.acquisition import acquire_geonorge_download

    http, calls = dl_client(**kwargs)
    with pytest.raises(AcquisitionError, match=msg):
        acquire_geonorge_download({**DL_ACQ, **acq}, {"type": "full"}, UUID_DL, http)
    if msg in ("not offered", "only national files"):
        assert calls["post"] == []  # nothing ordered


# --- Atom feed + GeoPackage ------------------------------------------------------------

FEED = "https://atom.example.test/feed.xml"
FILE = "https://atom.example.test/vern_50_25833_GPKG.zip"


def gpkg_zip(tmp_path, layers=("Vern",), crs="EPSG:25833") -> bytes:
    import numpy as np
    import pyogrio.raw

    path = tmp_path / "x.gpkg"
    for i, layer in enumerate(layers):
        polys = [shapely.box(270000 + k * 100, 7040000, 270050 + k * 100, 7040050) for k in range(2 + i)]
        pyogrio.raw.write(path, geometry=shapely.to_wkb(polys), field_data=[np.arange(len(polys))], fields=["n"],
                          layer=layer, driver="GPKG", geometry_type="Polygon", crs=crs, append=i > 0)
    return zipped({"x.gpkg": path.read_bytes()})


def atom_client(data: bytes, length=None, terms=("50", "GPKG")):
    from geonorge_spatialsearch.acquisition import HttpClient

    cats = "".join(f'<category term="{t}"/>' for t in terms)
    feed = f"""<feed xmlns="http://www.w3.org/2005/Atom"><updated>2026-12-04T06:00:59</updated>
<entry><id>{FILE}</id><updated>2026-12-04T01:40:11</updated>{cats}
<link rel="alternate" href="{FILE}" length="{length if length is not None else len(data)}"/></entry>
<entry><id>other</id><category term="03"/><category term="GPKG"/><link rel="alternate" href="https://x/other.zip"/></entry>
</feed>""".encode()

    def get_file(url):
        return (feed, {}) if url == FEED else (data, {"last-modified": "Fri, 04 Dec 2026 01:40:11 GMT"})

    return HttpClient(lambda u: pytest.fail(), lambda u, b: pytest.fail(), get_file)


ATOM_ACQ = {"url": FEED, "entry_terms": ["50", "GPKG"], "layers": ["Vern"], "crs": "EPSG:25833"}
BBOX = {"type": "bbox", "bbox": [10.2, 63.35, 10.6, 63.48]}


def test_atom_selects_entry_and_reads_gpkg_layer(tmp_path):
    from geonorge_spatialsearch.acquisition import acquire_atom

    ex = acquire_atom(ATOM_ACQ, BBOX, atom_client(gpkg_zip(tmp_path, layers=("Vern", "Grense"))))
    assert [fid for fid, _ in ex.features] == ["x.gpkg/Vern/1", "x.gpkg/Vern/2"]  # only the allowlisted layer
    assert ex.part_counts == {"Vern": 2} and ex.filter_to_scope
    assert ex.provenance["source_updated_at"] == "2026-12-04T01:40:11+00:00"


@pytest.mark.parametrize(
    "kwargs, acq, msg",
    [
        ({"length": 5}, {}, "feed advertises 5"),
        ({"terms": ("50",)}, {}, "0 entries match"),
        ({}, {"layers": ["Missing"]}, "not found"),
        ({}, {"crs": "EPSG:25832"}, "differs from expected"),
    ],
)
def test_atom_failures(tmp_path, kwargs, acq, msg):
    from geonorge_spatialsearch.acquisition import acquire_atom

    with pytest.raises(AcquisitionError, match=msg):
        acquire_atom({**ATOM_ACQ, **acq}, BBOX, atom_client(gpkg_zip(tmp_path), **kwargs))
