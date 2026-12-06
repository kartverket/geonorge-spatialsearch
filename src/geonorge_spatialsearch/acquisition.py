"""Source acquisition adapters. They return raw features plus provenance; they do
not normalise geometry or compute cells.
"""

from __future__ import annotations

import io
import json
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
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


def _wfs_root(doc: bytes, url: str) -> tuple[dict[str, str], int]:
    """Root attributes of a WFS 2.0 response and its number of wfs:member children.

    Only the XML envelope is inspected here; feature content is read by GDAL.
    """
    attrs: dict[str, str] = {}
    members = 0
    depth = 0
    try:
        for event, el in ET.iterparse(io.BytesIO(doc), events=("start", "end")):
            if event == "start":
                depth += 1
                if depth == 1:
                    if el.tag != f"{{{WFS_NS}}}FeatureCollection":
                        text = " ".join("".join(el.itertext()).split())[:300] if el.tag.endswith("ExceptionReport") else ""
                        raise AcquisitionError(f"{url}: expected wfs:FeatureCollection, got {el.tag} {text}".strip())
                    attrs = dict(el.attrib)
            else:
                if depth == 2 and el.tag == f"{{{WFS_NS}}}member":
                    members += 1
                if depth == 2:
                    el.clear()
                depth -= 1
    except ET.ParseError as exc:
        raise AcquisitionError(f"{url}: invalid XML: {exc}") from exc
    return attrs, members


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
    import pyogrio.raw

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
        fids: list[str] = []
        geoms: list[dict | None] = []
        if members:
            meta, _, wkb, fields = pyogrio.raw.read(doc, columns=["gml_id"], DOWNLOAD_SCHEMA="NO")
            names = list(meta["fields"])
            ids = fields[names.index("gml_id")] if "gml_id" in names else [None] * len(wkb)
            for i, (fid, w) in enumerate(zip(ids, wkb)):
                fids.append(f"{type_name}/{fid if fid is not None else f'#{i}'}")
                geoms.append(None if w is None else shapely.geometry.mapping(shapely.from_wkb(w)))
        if not (expected == members == len(geoms)):
            raise AcquisitionError(
                f"{type_name}: hits={expected}, wfs:member={members}, read by GDAL={len(geoms)}; incomplete or unreadable"
            )
        after = _wfs_root(fetch_bytes(hits_url), hits_url)[0].get("numberMatched")
        if after != matched:
            raise AcquisitionError(f"{type_name}: numberMatched changed from {matched} to {after} during extraction")
        features.extend(zip(fids, geoms))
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


def acquire(acquisition: dict, scope: dict, base_dir: Path) -> Extraction:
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
    raise AcquisitionError(f"acquisition type {kind!r} is not implemented in this prototype slice")
