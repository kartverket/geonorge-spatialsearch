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

    # Turrutebasen now uses the Download API (config); the WFS adapter is tested directly.
    acq = {
        "url": "https://wfs.geonorge.no/skwms1/wfs.turogfriluftsruter",
        "namespaces": {"app": "http://skjema.geonorge.no/SOSI/produktspesifikasjon/TurOgFriluftsruter/20171210"},
        "type_names": ["app:Fotrute", "app:RuteInfoPunkt"],
        "srs_name": "urn:ogc:def:crs:EPSG::25833",
        "bbox_crs": "urn:ogc:def:crs:EPSG::4258",
        "bbox_pad_deg": 0.0,
    }
    scope = {"type": "bbox", "bbox": [10.38, 63.40, 10.45, 63.44]}
    ex = acquire_wfs(acq, scope)
    assert ex.features and ex.advertised_count == len(ex.features)
    t = SourceTransform(ex.crs, ex.axis_order)
    area = box(*scope["bbox"])
    for fid, g in ex.features:
        geom = normalize_source_geometry(g, t, Region()).geometry
        assert geom.intersects(area), fid  # transformed to lon/lat and inside the requested bbox


def test_brannstasjoner_download_api_national_file():
    from geonorge_spatialsearch.acquisition import acquire_geonorge_download

    cfg = load_config(ROOT / "config" / "datasets.yaml")
    d = cfg.dataset("0ccce81d-a72e-46ca-8bd9-57b362376485")
    ex = acquire_geonorge_download(d.acquisition, d.scope, d.uuid)
    assert len(ex.features) > 100 and ex.crs == "EPSG:25833"
    assert ex.provenance["files"][0]["last_modified"]


def test_naturvern_atom_trondelag_gpkg():
    from geonorge_spatialsearch.acquisition import acquire_atom

    cfg = load_config(ROOT / "config" / "datasets.yaml")
    d = cfg.dataset("5857ec0a-8d2c-4cd8-baa2-0dc54ae213b4")
    ex = acquire_atom(d.acquisition, d.scope)
    assert ex.part_counts["Naturvernområde"] > 0 and ex.filter_to_scope
    assert {g["type"] for _, g in ex.features if g} <= {"Polygon", "MultiPolygon"}
