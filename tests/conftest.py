import math
from pathlib import Path

import h3
import pytest
from shapely.geometry.base import BaseGeometry

from geonorge_spatialsearch.cells import CellPolicy, cell_polygon
from geonorge_spatialsearch.config import load_config
from geonorge_spatialsearch.store import Store

ROOT = Path(__file__).resolve().parent.parent
SYNTHETIC_CONFIG = ROOT / "config" / "synthetic_datasets.yaml"
RES = 8


@pytest.fixture
def policy() -> CellPolicy:
    return CellPolicy(RES)


@pytest.fixture
def config():
    return load_config(SYNTHETIC_CONFIG)


@pytest.fixture
def store(tmp_path, config) -> Store:
    s = Store(tmp_path / "index.sqlite", config.policy)
    s.sync_registry(config.datasets)
    return s


def brute_force_cells(geom: BaseGeometry, res: int = RES, eps: float = 0.0) -> set[str]:
    """Reference cover independent of H3 polygon modes: every cell in a generous
    grid disk whose planar polygon is within eps of geom (eps=0: intersects)."""
    x0, y0, x1, y1 = geom.bounds
    lat = (y0 + y1) / 2
    extent_m = max((x1 - x0) * 111_320 * math.cos(math.radians(lat)), (y1 - y0) * 110_570)
    edge = h3.average_hexagon_edge_length(res, "m")
    k = int(extent_m / (edge * 1.5)) + 4
    seed = h3.latlng_to_cell(geom.centroid.y, geom.centroid.x, res)
    out = set()
    for c in h3.grid_disk(seed, k):
        p = cell_polygon(c)
        if (p.distance(geom) <= eps) if eps else p.intersects(geom):
            out.add(c)
    return out


def cells_at_vertex(cell: str, vertex_index: int) -> tuple[tuple[float, float], set[str]]:
    """(lon, lat) of a cell vertex and the cells sharing it."""
    lat, lng = h3.cell_to_boundary(cell)[vertex_index]
    sharing = {
        c for c in h3.grid_disk(cell, 1)
        if any(abs(a - lat) < 1e-9 and abs(b - lng) < 1e-9 for a, b in h3.cell_to_boundary(c))
    }
    return (lng, lat), sharing
