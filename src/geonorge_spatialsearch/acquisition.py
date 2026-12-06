"""Source acquisition adapters. They return raw features plus provenance; they do
not normalise geometry or compute cells.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin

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
        if advertised is None and isinstance(page.get("numberMatched"), int):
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
            "crs": crs,
            "axis_order": "xy",
        },
        complete=True,
        advertised_count=advertised,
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
    raise AcquisitionError(f"acquisition type {kind!r} is not implemented in this prototype slice")
