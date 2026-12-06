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
