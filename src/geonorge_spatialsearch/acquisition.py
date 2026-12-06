"""Source acquisition adapters. They return raw features plus provenance; they do
not normalise geometry or compute cells.
"""

from __future__ import annotations

import email.utils
import hashlib
import io
import json
import shutil
import tempfile
import time
import warnings
import zipfile
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC
from pathlib import Path
from urllib.parse import urlencode, urljoin

import shapely
import shapely.geometry
from pyproj import CRS

from .geometry import AxisOrder
from .store import utcnow


class AcquisitionError(RuntimeError):
    """Retrieval failed or is incomplete; must never be treated as empty data."""


@dataclass
class Extraction:
    features: list[tuple[str, dict | None]]  # (feature id, GeoJSON geometry or None)
    crs: str
    axis_order: AxisOrder
    scope: dict
    provenance: dict
    complete: bool
    advertised_count: int | None = None
    warnings: list[str] = field(default_factory=list)
    # Features per collection / feature type, used to detect suspicious drops.
    part_counts: dict[str, int] = field(default_factory=dict)
    # True when the source product is larger than the declared bbox scope: the indexer
    # then keeps only features intersecting the scope bbox (and counts the rest).
    filter_to_scope: bool = False


def _feature_id(feat: dict, i: int) -> str:
    fid = feat.get("id")
    return str(fid) if fid is not None else f"#{i}"


def read_local_geojson(
    path: str | Path,
    *,
    crs: str | None = None,
    axis_order: AxisOrder = "xy",
    scope: dict | None = None,
    layer: str | None = None,
) -> Extraction:
    """Read a GeoJSON FeatureCollection from disk.

    RFC 7946 GeoJSON is CRS84 lon/lat; a legacy ``crs`` member must agree with
    the configured CRS if both are given.
    """
    path = Path(path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AcquisitionError(f"cannot read {path}: {exc}") from exc
    if doc.get("type") != "FeatureCollection":
        raise AcquisitionError(f"{path} is not a GeoJSON FeatureCollection")
    file_crs = ((doc.get("crs") or {}).get("properties") or {}).get("name")
    if crs and file_crs and crs != file_crs:
        raise AcquisitionError(f"configured CRS {crs} conflicts with file CRS {file_crs}")
    effective_crs = crs or file_crs or "OGC:CRS84"
    feats = [(_feature_id(f, i), f.get("geometry")) for i, f in enumerate(doc.get("features") or [])]
    return Extraction(
        features=feats,
        crs=effective_crs,
        axis_order=axis_order,
        scope=scope or {"type": "unknown"},
        provenance={
            "mechanism": "local_file",
            "source": str(path),
            "layer": layer,
            "retrieved_at": utcnow(),
            "crs": effective_crs,
            "axis_order": axis_order,
        },
        complete=True,
        advertised_count=len(feats),
    )


FetchJson = Callable[[str], dict]


def fetch_ogc_api_features(
    items_url: str,
    fetch_json: FetchJson,
    *,
    scope: dict,
    max_pages: int = 10_000,
    crs: str = "OGC:CRS84",
) -> Extraction:
    """Follow ``rel=next`` links of an OGC API Features ``/items`` response.

    ``fetch_json`` is injected (no network access in tests). Raises
    ``AcquisitionError`` on fetch errors, link loops, page limit with pages
    remaining, or a retrieved count that disagrees with ``numberMatched``.
    The default response CRS of OGC API Features Core is CRS84 (lon/lat).
    """
    seen: set[str] = set()
    url: str | None = items_url
    feats: list[tuple[str, dict | None]] = []
    advertised: int | None = None
    first_timestamp: str | None = None
    pages = 0
    while url is not None:
        if url in seen:
            raise AcquisitionError(f"pagination loop detected at {url}")
        if pages >= max_pages:
            raise AcquisitionError(f"page limit {max_pages} reached with more pages advertised")
        seen.add(url)
        try:
            page = fetch_json(url)
        except Exception as exc:
            raise AcquisitionError(f"fetch failed for {url} after {len(feats)} features: {exc}") from exc
        pages += 1
        if page.get("type") != "FeatureCollection":
            raise AcquisitionError(f"unexpected response type at {url}")
        if pages == 1:
            first_timestamp = page.get("timeStamp")
            if isinstance(page.get("numberMatched"), int):
                advertised = page["numberMatched"]
        for f in page.get("features") or []:
            feats.append((_feature_id(f, len(feats)), f.get("geometry")))
        nxt = [l for l in page.get("links") or [] if l.get("rel") == "next" and l.get("href")]
        url = urljoin(url, nxt[0]["href"]) if nxt else None
    if advertised is not None and advertised != len(feats):
        raise AcquisitionError(f"retrieved {len(feats)} features but numberMatched={advertised}")
    ids = [fid for fid, _ in feats if not fid.startswith("#")]
    if len(set(ids)) != len(ids):
        # Overlapping pages with a matching total imply other features were skipped.
        raise AcquisitionError("duplicate feature ids across pages; paging is not stable")
    warnings = [] if advertised is not None else [f"{items_url}: no numberMatched; completeness relies on next links only"]
    return Extraction(
        features=feats,
        crs=crs,
        axis_order="xy",
        scope=scope,
        provenance={
            "mechanism": "ogc_api_features",
            "source": items_url,
            "pages": pages,
            "retrieved_at": utcnow(),
            "response_timestamp": first_timestamp,
            "crs": crs,
            "axis_order": "xy",
        },
        complete=True,
        advertised_count=advertised,
        warnings=warnings,
    )


CRS84_URIS = {
    "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
    "https://www.opengis.net/def/crs/OGC/1.3/CRS84",
}
USER_AGENT = "geonorge-spatialsearch-prototype/0.1 (academic proof of concept)"


def http_get_json(url: str, timeout: float = 60.0) -> dict:
    """GET a JSON/GeoJSON document. A ``Content-Crs`` header other than CRS84 is
    an error, because callers assume the OGC API Features default (lon/lat)."""
    req = urllib.request.Request(
        url, headers={"Accept": "application/geo+json, application/json;q=0.9", "User-Agent": USER_AGENT}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_crs = (resp.headers.get("Content-Crs") or "").strip().strip("<>")
            if content_crs and content_crs not in CRS84_URIS:
                raise AcquisitionError(f"unexpected Content-Crs {content_crs!r} at {url}")
            ctype = resp.headers.get("Content-Type") or ""
            if "json" not in ctype:
                raise AcquisitionError(f"unexpected Content-Type {ctype!r} at {url}")
            return json.loads(resp.read())
    except AcquisitionError:
        raise
    except (OSError, ValueError) as exc:  # URLError/HTTPError/timeouts are OSError
        raise AcquisitionError(f"GET {url} failed: {exc}") from exc


def http_get_xml(url: str, timeout: float = 120.0) -> bytes:
    """GET an XML/GML document as bytes."""
    req = urllib.request.Request(url, headers={"Accept": "application/gml+xml, text/xml;q=0.9", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type") or ""
            if "xml" not in ctype:
                raise AcquisitionError(f"unexpected Content-Type {ctype!r} at {url}")
            return resp.read()
    except AcquisitionError:
        raise
    except OSError as exc:
        raise AcquisitionError(f"GET {url} failed: {exc}") from exc


WFS_NS = "http://www.opengis.net/wfs/2.0"
FetchBytes = Callable[[str], bytes]


GML_MEMBER_TAGS = {"member", "featureMember"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _gml_envelope(doc: bytes | Path, url: str, root_tags: set[str]) -> tuple[dict[str, str], int]:
    """Root attributes of a GML/WFS feature collection and its number of feature members.

    Counts ``wfs:member``/``gml:featureMember`` (one feature each) and the children of
    ``gml:featureMembers``. Only the XML envelope is inspected; features are read by GDAL.
    """
    attrs: dict[str, str] = {}
    members = 0
    depth = 0
    in_members_block = False
    try:
        source = io.BytesIO(doc) if isinstance(doc, bytes) else str(doc)
        for event, el in ET.iterparse(source, events=("start", "end")):
            if event == "start":
                depth += 1
                if depth == 1:
                    if el.tag not in root_tags:
                        text = " ".join("".join(el.itertext()).split())[:300] if el.tag.endswith("ExceptionReport") else ""
                        raise AcquisitionError(f"{url}: unexpected root element {el.tag} {text}".strip())
                    attrs = dict(el.attrib)
                elif depth == 2:
                    in_members_block = _local(el.tag) == "featureMembers"
                continue
            if depth == 2:
                if _local(el.tag) in GML_MEMBER_TAGS:
                    members += 1
                el.clear()
            elif depth == 3 and in_members_block:
                members += 1
                el.clear()
            depth -= 1
    except ET.ParseError as exc:
        raise AcquisitionError(f"{url}: invalid XML: {exc}") from exc
    return attrs, members


WFS_ROOT = {f"{{{WFS_NS}}}FeatureCollection"}
GML_ROOTS = WFS_ROOT | {"{http://www.opengis.net/gml/3.2}FeatureCollection"}


def _wfs_root(doc: bytes, url: str) -> tuple[dict[str, str], int]:
    return _gml_envelope(doc, url, WFS_ROOT)


def _read_gml(doc: bytes | Path, prefix: str) -> tuple[list[tuple[str, dict | None]], set[str], dict[str, int]]:
    """Read all layers of a GML document with GDAL. Returns features, layer CRSs and
    per-layer feature counts."""
    import pyogrio
    import pyogrio.raw

    # Never fetch remote application schemas (GDAL >= 3.10); only geometry and gml_id are used.
    pyogrio.set_gdal_config_options({"GML_DOWNLOAD_SCHEMA": "NO"})
    out: list[tuple[str, dict | None]] = []
    crs: set[str] = set()
    counts: dict[str, int] = {}
    for layer, _ in pyogrio.list_layers(doc):
        meta, _, wkb, fields = pyogrio.raw.read(doc, layer=layer, columns=["gml_id"])
        if meta["crs"]:
            crs.add(meta["crs"])
        names = list(meta["fields"])
        ids = fields[names.index("gml_id")] if "gml_id" in names else [None] * len(wkb)
        for i, (fid, w) in enumerate(zip(ids, wkb)):
            out.append(
                (f"{prefix}/{fid if fid is not None else f'{layer}#{i}'}", None if w is None else shapely.geometry.mapping(shapely.from_wkb(w)))
            )
        counts[layer] = len(wkb)
    return out, crs, counts


def _bbox_param(scope_bbox, pad: float, bbox_crs: str) -> str:
    x0, y0, x1, y1 = scope_bbox
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    crs = CRS.from_user_input(bbox_crs)
    if crs.axis_info and crs.axis_info[0].direction.lower() in ("north", "south"):
        vals = (y0, x0, y1, x1)  # authority axis order lat/lon (WFS 2.0 with urn CRS)
    else:
        vals = (x0, y0, x1, y1)
    return ",".join(f"{v:.6f}" for v in vals) + "," + bbox_crs


def acquire_wfs(acquisition: dict, scope: dict, fetch_bytes: FetchBytes = http_get_xml) -> Extraction:
    """Fetch an explicit allowlist of WFS 2.0 feature types, bounded by the scope bbox.

    The service does not implement result paging, so each type is fetched in one
    request and completeness is checked against ``resultType=hits``: the hits
    count, the number of wfs:member elements and the number of features GDAL
    reads must all agree, and a second hits request after the GetFeature must
    return the same count (detects source changes during extraction).
    """
    import pyogrio

    url = acquisition["url"].rstrip("?")
    type_names = acquisition.get("type_names")
    if not type_names:
        raise AcquisitionError("wfs requires an explicit 'type_names' allowlist")
    srs_name = acquisition["srs_name"]
    base = {
        "service": "WFS",
        "version": acquisition.get("version", "2.0.0"),
        "request": "GetFeature",
    }
    if acquisition.get("namespaces"):
        base["namespaces"] = ",".join(f"xmlns({p}={u})" for p, u in acquisition["namespaces"].items())
    if scope.get("type") == "bbox":
        base["bbox"] = _bbox_param(scope["bbox"], float(acquisition.get("bbox_pad_deg", 0.001)), acquisition["bbox_crs"])
    elif scope.get("type") != "full":
        raise AcquisitionError(f"scope type {scope.get('type')!r} cannot be used for extraction")
    features: list[tuple[str, dict | None]] = []
    per_type = {}
    for type_name in type_names:
        params = {**base, "typeNames": type_name}
        hits_url = f"{url}?{urlencode({**params, 'resultType': 'hits'})}"
        hits_attrs, _ = _wfs_root(fetch_bytes(hits_url), hits_url)
        matched = hits_attrs.get("numberMatched", "unknown")
        if not matched.isdigit():
            raise AcquisitionError(f"{type_name}: numberMatched={matched!r}; completeness cannot be verified")
        expected = int(matched)
        get_url = f"{url}?{urlencode({**params, 'srsName': srs_name})}"
        doc = fetch_bytes(get_url)
        attrs, members = _wfs_root(doc, get_url)
        feats = _read_gml(doc, type_name)[0] if members else []
        geoms = [g for _, g in feats]
        if not (expected == members == len(geoms)):
            raise AcquisitionError(
                f"{type_name}: hits={expected}, wfs:member={members}, read by GDAL={len(geoms)}; incomplete or unreadable"
            )
        after = _wfs_root(fetch_bytes(hits_url), hits_url)[0].get("numberMatched")
        if after != matched:
            raise AcquisitionError(f"{type_name}: numberMatched changed from {matched} to {after} during extraction")
        features.extend(feats)
        per_type[type_name] = {
            "hits_url": hits_url,
            "get_url": get_url,
            "number_matched": expected,
            "retrieved": len(geoms),
            "response_timestamp": attrs.get("timeStamp"),
        }
    return Extraction(
        features=features,
        crs=srs_name,
        axis_order="authority",  # GML coordinates follow the srsName axis order
        scope=scope,
        provenance={
            "mechanism": "wfs",
            "source": url,
            "type_names": per_type,
            "retrieved_at": utcnow(),
            "crs": srs_name,
            "axis_order": "authority",
            "reader": f"GDAL {pyogrio.__gdal_version_string__} GML driver via pyogrio {pyogrio.__version__}",
        },
        complete=True,
        advertised_count=sum(t["number_matched"] for t in per_type.values()),
        part_counts={t: v["retrieved"] for t, v in per_type.items()},
    )


def acquire_ogc_api_features(acquisition: dict, scope: dict, fetch_json: FetchJson = http_get_json) -> Extraction:
    """Fetch an explicit allowlist of collections, bounded by the scope bbox.

    The request bbox is the scope bbox expanded by ``bbox_pad_deg`` to tolerate
    server-side bbox transformation; the declared scope stays the exact bbox.
    Feature ids are prefixed with the collection id (ids are per collection).
    """
    root = acquisition["url"].rstrip("/")
    collections = acquisition.get("collections")
    if not collections:
        raise AcquisitionError("ogc_api_features requires an explicit 'collections' allowlist")
    params: dict[str, str | int] = {"limit": int(acquisition.get("page_size", 1000)), "f": "json"}
    if scope.get("type") == "bbox":
        pad = float(acquisition.get("bbox_pad_deg", 0.001))
        x0, y0, x1, y1 = scope["bbox"]
        params["bbox"] = ",".join(f"{v:.6f}" for v in (x0 - pad, y0 - pad, x1 + pad, y1 + pad))
    elif scope.get("type") != "full":
        raise AcquisitionError(f"scope type {scope.get('type')!r} cannot be used for extraction")
    features: list[tuple[str, dict | None]] = []
    per_collection = {}
    warnings: list[str] = []
    for cid in collections:
        url = f"{root}/collections/{cid}/items?{urlencode(params)}"
        ex = fetch_ogc_api_features(url, fetch_json, scope=scope, max_pages=int(acquisition.get("max_pages", 1000)))
        features.extend((f"{cid}/{fid}", g) for fid, g in ex.features)
        warnings.extend(ex.warnings)
        per_collection[cid] = {
            "items_url": url,
            "pages": ex.provenance["pages"],
            "number_matched": ex.advertised_count,
            "retrieved": len(ex.features),
            "response_timestamp": ex.provenance["response_timestamp"],
        }
    counts = [c["number_matched"] for c in per_collection.values()]
    return Extraction(
        features=features,
        crs="OGC:CRS84",
        axis_order="xy",
        scope=scope,
        provenance={
            "mechanism": "ogc_api_features",
            "source": root,
            "collections": per_collection,
            "request_params": params,
            "retrieved_at": utcnow(),
            "crs": "OGC:CRS84",
            "axis_order": "xy",
        },
        complete=True,
        advertised_count=None if None in counts else sum(counts),
        warnings=warnings,
        part_counts={cid: c["retrieved"] for cid, c in per_collection.items()},
    )


# --- Geonorge Download API (nedlasting) -------------------------------------------------

REL = "http://rel.geonorge.no/download/"
MAX_ZIP_UNCOMPRESSED = 2 * 1024 * 1024 * 1024  # zip-bomb guard


@dataclass
class HttpClient:
    """HTTP operations used by the Download API adapter (injected in tests)."""

    get_json: Callable[[str], dict | list]
    post_json: Callable[[str, dict], dict]
    get_file: Callable[[str], tuple[bytes, dict[str, str]]]
    sleep: Callable[[float], None] = time.sleep


def _open(req: urllib.request.Request, timeout: float):
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except OSError as exc:
        raise AcquisitionError(f"{req.get_method()} {req.full_url} failed: {exc}") from exc


def _plain_get_json(url: str) -> dict | list:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    with _open(req, 60) as resp:
        try:
            return json.loads(resp.read())
        except ValueError as exc:
            raise AcquisitionError(f"GET {url}: invalid JSON: {exc}") from exc


def _post_json(url: str, body: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT},
    )
    with _open(req, 60) as resp:
        try:
            return json.loads(resp.read())
        except ValueError as exc:
            raise AcquisitionError(f"POST {url}: invalid JSON: {exc}") from exc


def _get_file(url: str) -> tuple[bytes, dict[str, str]]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with _open(req, 300) as resp:
        return resp.read(), {k.lower(): v for k, v in resp.headers.items()}


DEFAULT_HTTP = HttpClient(_plain_get_json, _post_json, _get_file)


def _link(doc: dict, rel: str, what: str) -> str:
    for link in doc.get("_links") or []:
        if link.get("rel") == REL + rel and link.get("href"):
            return link["href"]
    raise AcquisitionError(f"{what}: no link with rel {REL + rel}")


def _gml_from_zip(data: bytes, name: str, tmpdir: Path) -> list[tuple[str, Path]]:
    """Stream the .gml members of a zip to fixed file names in ``tmpdir``."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise AcquisitionError(f"{name}: not a zip file: {exc}") from exc
    infos = zf.infolist()
    if sum(i.file_size for i in infos) > MAX_ZIP_UNCOMPRESSED:
        raise AcquisitionError(f"{name}: uncompressed size exceeds {MAX_ZIP_UNCOMPRESSED} bytes")
    members = sorted((i for i in infos if i.filename.lower().endswith(".gml") and not i.is_dir()), key=lambda i: i.filename)
    if not members:
        raise AcquisitionError(f"{name}: no .gml file in archive ({[i.filename for i in infos]})")
    out = []
    for n, info in enumerate(members):
        path = tmpdir / f"member_{n}.gml"  # never use archive paths on disk
        with zf.open(info) as src, open(path, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        out.append((info.filename, path))
    return out


def acquire_geonorge_download(
    acquisition: dict, scope: dict, dataset_uuid: str, http: HttpClient = DEFAULT_HTTP
) -> Extraction:
    """Order and read one file product through a Geonorge Download API endpoint.

    Endpoints are discovered from the capabilities document via ``rel`` links (the
    hrefs differ per agency). The area/projection/format combination is checked
    against the area code list before ordering; an empty ``files`` list, a file
    that never becomes ready, a GML member count that differs from what GDAL reads,
    or a CRS other than the ordered projection are errors.

    Only national files (area type ``landsdekkende``) with scope ``full`` are
    supported in this slice: the extraction then is the complete product.
    """
    uuid = acquisition.get("metadata_uuid", dataset_uuid)
    area, projection, fmt = acquisition["area"], str(acquisition["projection"]), acquisition["format"]
    if area.get("type") != "landsdekkende" or scope.get("type") != "full":
        raise AcquisitionError("only national files (area type 'landsdekkende') with scope 'full' are supported")
    if fmt != "GML":
        raise AcquisitionError(f"format {fmt!r} not supported; use GML")
    caps_url = acquisition["capabilities_url"].rstrip("/") + "/" + uuid
    caps = http.get_json(caps_url)
    if not isinstance(caps, dict):
        raise AcquisitionError(f"{caps_url}: unexpected capabilities response")
    areas = http.get_json(_link(caps, "area", caps_url))
    match = [a for a in areas if a.get("type") == area["type"] and str(a.get("code")) == str(area["code"])]
    if not match:
        raise AcquisitionError(f"area {area} not offered for {uuid}")
    offered = {(str(p.get("code")), f.get("name")) for p in match[0].get("projections") or [] for f in p.get("formats") or []}
    if (projection, fmt) not in offered:
        raise AcquisitionError(f"projection {projection} / format {fmt} not offered for area {area}; offered: {sorted(offered)}")
    order_url = _link(caps, "order", caps_url)
    order = http.post_json(
        order_url,
        {
            "orderLines": [
                {
                    "metadataUuid": uuid,
                    "areas": [{"code": str(area["code"]), "type": area["type"], "name": area.get("name", "")}],
                    "projections": [{"code": projection}],
                    "formats": [{"name": fmt}],
                }
            ]
        },
    )
    files = [
        f for f in order.get("files") or []
        if str(f.get("area")) == str(area["code"]) and str(f.get("projection")) == projection and f.get("format") == fmt
    ]
    if not files:
        raise AcquisitionError(f"order {order.get('referenceNumber')} returned no matching files; refusing to treat as empty")
    polls = int(acquisition.get("max_polls", 12))
    while any(f.get("status") != "ReadyForDownload" for f in files):
        if polls <= 0:
            raise AcquisitionError(f"order {order.get('referenceNumber')}: files not ready: {[f.get('status') for f in files]}")
        polls -= 1
        http.sleep(float(acquisition.get("poll_seconds", 5)))
        self_url = next((l["href"] for l in order.get("_links") or [] if l.get("rel") == "self"), None)
        if not self_url:
            raise AcquisitionError(f"order {order.get('referenceNumber')}: no self link to poll")
        order = http.get_json(self_url)
        wanted = {x.get("fileId") for x in files}
        files = [f for f in order.get("files") or [] if f.get("fileId") in wanted]
        if len(files) != len(wanted):
            raise AcquisitionError(f"order {order.get('referenceNumber')}: files disappeared while polling")
    features: list[tuple[str, dict | None]] = []
    file_prov, part_counts = [], {}
    for f in files:
        data, headers = http.get_file(f["downloadUrl"])
        with tempfile.TemporaryDirectory() as tmp:
            for gml_name, path in _gml_from_zip(data, f.get("name", "file"), Path(tmp)):
                _, members = _gml_envelope(path, gml_name, GML_ROOTS)
                feats, crs, layer_counts = _read_gml(path, gml_name)
                if members != len(feats):
                    raise AcquisitionError(f"{gml_name}: {members} GML members but GDAL read {len(feats)}")
                if crs - {f"EPSG:{projection}"}:
                    raise AcquisitionError(f"{gml_name}: CRS {sorted(crs)} differs from ordered EPSG:{projection}")
                features.extend(feats)
                for layer, n in layer_counts.items():
                    part_counts[layer] = part_counts.get(layer, 0) + n
        file_prov.append(
            {
                "name": f.get("name"),
                "file_id": f.get("fileId"),
                "download_url": f.get("downloadUrl"),
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "last_modified": headers.get("last-modified"),
                "etag": headers.get("etag"),
            }
        )
    last_modified = [p["last_modified"] for p in file_prov if p["last_modified"]]
    return Extraction(
        features=features,
        crs=f"EPSG:{projection}",
        axis_order="xy",  # EUREF89 UTM: east/north in GML and in the EPSG definition
        scope=scope,
        provenance={
            "mechanism": "geonorge_download",
            "source": order_url,
            "order_reference": order.get("referenceNumber"),
            "area": area,
            "projection": projection,
            "format": fmt,
            "files": file_prov,
            "retrieved_at": utcnow(),
            "source_updated_at": _http_date_to_iso(max(last_modified, key=_http_date_to_iso)) if last_modified else None,
            "source_updated_basis": "HTTP Last-Modified of the downloaded file" if last_modified else None,
            "crs": f"EPSG:{projection}",
            "axis_order": "xy",
        },
        complete=True,
        advertised_count=None,
        warnings=["file product: no independent feature count is published; GML member count checked against GDAL"],
        part_counts=part_counts,
    )


def _http_date_to_iso(value: str) -> str:
    return email.utils.parsedate_to_datetime(value).astimezone(UTC).isoformat(timespec="seconds")


# --- Atom feed with file products ------------------------------------------------------

ATOM_NS = "{http://www.w3.org/2005/Atom}"


def _read_vector_file(path: Path, layers: list[str], prefix: str) -> tuple[list[tuple[str, dict | None]], dict[str, int], set[str]]:
    """Read allowlisted layers of a file GDAL can open (e.g. GeoPackage)."""
    import pyogrio
    import pyogrio.raw

    with warnings.catch_warnings():
        # Measured (M) geometries are read without M; recorded in provenance instead.
        warnings.filterwarnings("ignore", message="Measured \\(M\\) geometry types are not supported")
        return _read_layers(path, layers, prefix)


def _read_layers(path: Path, layers: list[str], prefix: str) -> tuple[list[tuple[str, dict | None]], dict[str, int], set[str]]:
    import pyogrio
    import pyogrio.raw

    available = {name for name, _ in pyogrio.list_layers(path)}
    missing = [l for l in layers if l not in available]
    if missing:
        raise AcquisitionError(f"{path.name}: layers {missing} not found; available {sorted(available)}")
    feats: list[tuple[str, dict | None]] = []
    counts: dict[str, int] = {}
    crs: set[str] = set()
    for layer in layers:
        info = pyogrio.read_info(path, layer=layer)
        meta, fids, wkb, _ = pyogrio.raw.read(path, layer=layer, read_geometry=True, return_fids=True, force_2d=True, columns=[])
        if info["features"] != len(wkb):
            raise AcquisitionError(f"{path.name}/{layer}: layer reports {info['features']} features, read {len(wkb)}")
        if meta["crs"]:
            crs.add(meta["crs"])
        for fid, w in zip(fids, wkb):
            feats.append((f"{prefix}/{layer}/{fid}", None if w is None else shapely.geometry.mapping(shapely.from_wkb(w))))
        counts[layer] = len(wkb)
    return feats, counts, crs


def acquire_atom(acquisition: dict, scope: dict, http: HttpClient = DEFAULT_HTTP) -> Extraction:
    """Download one file product selected from an Atom dataset feed.

    Exactly one entry must carry all configured category terms (format, CRS, area).
    The download must match the entry's advertised length; allowlisted layers are
    read with GDAL. If the scope is a bbox the product may cover more (e.g. a
    county file), so ``filter_to_scope`` is set.
    """
    feed_url = acquisition["url"]
    terms = set(acquisition["entry_terms"])
    feed_bytes, feed_headers = http.get_file(feed_url)
    try:
        root = ET.fromstring(feed_bytes)
    except ET.ParseError as exc:
        raise AcquisitionError(f"{feed_url}: invalid XML: {exc}") from exc
    if root.tag != ATOM_NS + "feed":
        raise AcquisitionError(f"{feed_url}: not an Atom feed ({root.tag})")
    entries = [e for e in root.findall(ATOM_NS + "entry") if terms <= {c.get("term") for c in e.findall(ATOM_NS + "category")}]
    if len(entries) != 1:
        raise AcquisitionError(f"{feed_url}: {len(entries)} entries match {sorted(terms)}; expected exactly 1")
    entry = entries[0]
    links = [l for l in entry.findall(ATOM_NS + "link") if l.get("rel", "alternate") == "alternate" and l.get("href")]
    if len(links) != 1:
        raise AcquisitionError(f"{feed_url}: entry has {len(links)} download links; expected 1")
    href, length = links[0].get("href"), links[0].get("length")
    data, headers = http.get_file(href)
    if length is not None and int(length) != len(data):
        raise AcquisitionError(f"{href}: downloaded {len(data)} bytes, feed advertises {length}")
    if scope.get("type") not in ("bbox", "full"):
        raise AcquisitionError(f"scope type {scope.get('type')!r} cannot be used for extraction")
    suffix = acquisition.get("member_suffix", ".gpkg").lower()
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise AcquisitionError(f"{href}: not a zip file: {exc}") from exc
    if sum(i.file_size for i in zf.infolist()) > MAX_ZIP_UNCOMPRESSED:
        raise AcquisitionError(f"{href}: uncompressed size exceeds {MAX_ZIP_UNCOMPRESSED} bytes")
    members = [i for i in zf.infolist() if i.filename.lower().endswith(suffix) and not i.is_dir()]
    if len(members) != 1:
        raise AcquisitionError(f"{href}: {len(members)} '{suffix}' files in archive; expected 1")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / ("data" + suffix)  # never use archive paths on disk
        path.write_bytes(zf.read(members[0]))
        features, counts, crs = _read_vector_file(path, list(acquisition["layers"]), members[0].filename)
    expected_crs = acquisition["crs"]
    if crs - {expected_crs}:
        raise AcquisitionError(f"{href}: CRS {sorted(crs)} differs from expected {expected_crs}")
    last_modified = headers.get("last-modified")
    return Extraction(
        features=features,
        crs=expected_crs,
        axis_order="xy",
        scope=scope,
        provenance={
            "mechanism": "atom",
            "source": feed_url,
            "feed_updated": root.findtext(ATOM_NS + "updated"),
            "entry_id": entry.findtext(ATOM_NS + "id"),
            "entry_updated": entry.findtext(ATOM_NS + "updated"),  # no timezone in the feed; kept raw
            "entry_terms": sorted(terms),
            "file": {
                "url": href,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "last_modified": last_modified,
                "etag": headers.get("etag"),
                "member": members[0].filename,
            },
            "layers": counts,
            "geometry_handling": "read with GDAL force_2d; Z and M values dropped",
            "retrieved_at": utcnow(),
            "source_updated_at": _http_date_to_iso(last_modified) if last_modified else None,
            "source_updated_basis": "HTTP Last-Modified of the downloaded file" if last_modified else None,
            "crs": expected_crs,
            "axis_order": "xy",
        },
        complete=True,
        warnings=["file product: no independent feature count is published; GDAL layer count checked"],
        part_counts=counts,
        filter_to_scope=scope.get("type") == "bbox",
    )


def acquire(acquisition: dict, scope: dict, base_dir: Path, dataset_uuid: str | None = None) -> Extraction:
    """Dispatch on the configured acquisition type."""
    kind = acquisition.get("type")
    if kind == "local_file":
        return read_local_geojson(
            base_dir / acquisition["path"],
            crs=acquisition.get("crs"),
            axis_order=acquisition.get("axis_order", "xy"),
            scope=scope,
            layer=acquisition.get("layer"),
        )
    if kind == "ogc_api_features":
        return acquire_ogc_api_features(acquisition, scope)
    if kind == "wfs":
        return acquire_wfs(acquisition, scope)
    if kind == "atom":
        return acquire_atom(acquisition, scope)
    if kind == "geonorge_download":
        if dataset_uuid is None and "metadata_uuid" not in acquisition:
            raise AcquisitionError("geonorge_download needs the dataset metadata UUID")
        return acquire_geonorge_download(acquisition, scope, dataset_uuid or acquisition["metadata_uuid"])
    raise AcquisitionError(f"acquisition type {kind!r} is not implemented in this prototype slice")
