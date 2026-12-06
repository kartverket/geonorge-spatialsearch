"""Opt-in tests against live services: uv run pytest -m live"""

import pytest
from shapely.geometry import Point, box

from geonorge_spatialsearch.acquisition import acquire_ogc_api_features
from geonorge_spatialsearch.config import load_config

from conftest import ROOT

pytestmark = pytest.mark.live


def test_ngu_grunnvannsborehull_small_bbox():
    cfg = load_config(ROOT / "config" / "datasets.yaml")
    d = cfg.dataset("82cd33ef-52dd-4c83-b2d6-e55a0941b33b")
    scope = {"type": "bbox", "bbox": [10.38, 63.42, 10.42, 63.44]}
    ex = acquire_ogc_api_features({**d.acquisition, "bbox_pad_deg": 0.0}, scope)
    assert ex.features and ex.advertised_count == len(ex.features)
    area = box(*scope["bbox"])
    for fid, g in ex.features:
        assert g["type"] == "Point"
        assert area.intersects(Point(g["coordinates"][:2])), fid  # lon/lat order, inside bbox


def test_turrutebasen_wfs_small_bbox():
    from geonorge_spatialsearch.acquisition import acquire_wfs
    from geonorge_spatialsearch.geometry import Region, SourceTransform, normalize_source_geometry

    cfg = load_config(ROOT / "config" / "datasets.yaml")
    d = cfg.dataset("d1422d17-6d95-4ef1-96ab-8af31744dd63")
    scope = {"type": "bbox", "bbox": [10.38, 63.40, 10.45, 63.44]}
    ex = acquire_wfs({**d.acquisition, "bbox_pad_deg": 0.0}, scope)
    assert ex.features and ex.advertised_count == len(ex.features)
    t = SourceTransform(ex.crs, ex.axis_order)
    area = box(*scope["bbox"])
    for fid, g in ex.features:
        geom = normalize_source_geometry(g, t, Region()).geometry
        assert geom.intersects(area), fid  # transformed to lon/lat and inside the requested bbox
