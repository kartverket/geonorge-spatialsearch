"""Evaluate dataset-level candidate classification against direct geometry
intersection on the SAME acquired source features.

For each random query polygon inside the dataset's indexed scope:
  reference positive = at least one source feature intersects the query (Shapely,
                       planar lon/lat, closed sets: boundary contact counts)
  index positive     = the dataset is returned as a candidate by search()

Run (live acquisition, bounded by the configured scope):
  uv run python experiments/eval_reference.py --dataset 82cd33ef-52dd-4c83-b2d6-e55a0941b33b
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import random
import statistics
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import h3
import shapely
from shapely import affinity
from shapely.geometry import Polygon, box, mapping

from geonorge_spatialsearch.acquisition import acquire
from geonorge_spatialsearch.config import load_config
from geonorge_spatialsearch.geometry import SourceTransform, normalize_source_geometry
from geonorge_spatialsearch.indexer import refresh_dataset
from geonorge_spatialsearch.search import search
from geonorge_spatialsearch.store import Store

ROOT = Path(__file__).resolve().parent.parent
# Query size classes: approximate side length in metres.
SIZES = {"site_200m": 200, "local_2km": 2_000, "larger_10km": 10_000}


def random_query(rng: random.Random, scope_bbox, side_m: float) -> Polygon:
    x0, y0, x1, y1 = scope_bbox
    lat = rng.uniform(y0, y1)
    dlat = side_m / 110_570
    dlon = side_m / (111_320 * math.cos(math.radians(lat)))
    cx = rng.uniform(x0 + dlon, x1 - dlon)
    cy = rng.uniform(y0 + dlat, y1 - dlat)
    kind = rng.choice(["rect", "triangle"])
    if kind == "rect":
        g = box(cx - dlon / 2, cy - dlat * rng.uniform(0.2, 0.5), cx + dlon / 2, cy + dlat * rng.uniform(0.2, 0.5))
    else:
        g = Polygon([(cx + dlon * rng.uniform(-0.5, 0.5), cy + dlat * rng.uniform(-0.5, 0.5)) for _ in range(3)])
        if not g.is_valid or g.area == 0:
            g = box(cx - dlon / 4, cy - dlat / 4, cx + dlon / 4, cy + dlat / 4)
    return affinity.rotate(g, rng.uniform(0, 90), origin="centroid")


def ratio(num: int, den: int):
    return None if den == 0 else round(num / den, 4)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config" / "datasets.yaml"))
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--queries", type=int, default=200, help="per size class")
    ap.add_argument("--seed", type=int, default=20261206)
    ap.add_argument("--resolution", type=int, help="override index resolution")
    ap.add_argument("--out", default=str(ROOT / "experiments" / "results"))
    ap.add_argument("--query-bbox", type=float, nargs=4, metavar=("MINLON", "MINLAT", "MAXLON", "MAXLAT"),
                    help="where to place queries; required when the dataset scope is not a bbox")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.resolution:
        from geonorge_spatialsearch.cells import CellPolicy

        cfg.policy = CellPolicy(args.resolution)
    d = cfg.dataset(args.dataset)
    query_bbox = args.query_bbox or (d.scope.get("bbox") if d.scope.get("type") == "bbox" else None)
    if query_bbox is None:
        ap.error("dataset scope is not a bbox; pass --query-bbox")

    t0 = time.perf_counter()
    extraction = acquire(d.acquisition, d.scope, cfg.base_dir, d.uuid)
    t_acq = time.perf_counter() - t0
    transform = SourceTransform(extraction.crs, extraction.axis_order)
    geoms = [normalize_source_geometry(g, transform, cfg.region).geometry for _, g in extraction.features]
    geoms = [g for g in geoms if g is not None]
    tree = shapely.STRtree(geoms)

    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "eval.sqlite", cfg.policy)
        store.sync_registry([d])
        t0 = time.perf_counter()
        out = refresh_dataset(store, d, cfg, acquire_fn=lambda _: extraction)
        t_index = time.perf_counter() - t0
        assert out.status == "succeeded", out.error
        db_bytes = (Path(tmp) / "eval.sqlite").stat().st_size

        rng = random.Random(args.seed)
        results = {}
        false_negatives = []
        for name, side in SIZES.items():
            tp = fp = fn = tn = 0
            lat_ms, qcells = [], []
            for i in range(args.queries):
                q = random_query(rng, query_bbox, side)
                ref = len(tree.query(q, predicate="intersects")) > 0
                t = time.perf_counter()
                res = search(store, mapping(q), cfg.region, cfg.limits)
                lat_ms.append((time.perf_counter() - t) * 1000)
                qcells.append(res["query"]["cell_count"])
                hit = any(c["uuid"] == d.uuid for c in res["candidates"])
                if hit and ref:
                    tp += 1
                elif hit:
                    fp += 1
                elif ref:
                    fn += 1
                    false_negatives.append({"size": name, "i": i, "query": mapping(q)})
                else:
                    tn += 1
            results[name] = {
                "queries": args.queries,
                "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                "precision": ratio(tp, tp + fp),
                "recall": ratio(tp, tp + fn),
                "median_query_cells": statistics.median(qcells),
                "search_latency_ms_median_warm": round(statistics.median(lat_ms), 2),
                "search_latency_ms_p95_warm": round(sorted(lat_ms)[int(0.95 * len(lat_ms)) - 1], 2),
            }

    report = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset": {"uuid": d.uuid, "title": d.title, "scope": d.scope},
        "query_bbox": list(query_bbox),
        "source": {k: extraction.provenance.get(k) for k in ("mechanism", "source", "retrieved_at")},
        "feature_count": len(extraction.features),
        "index": {**store.policy.describe(), "cell_count": out.stats["cell_count"], "sqlite_bytes_single_dataset": db_bytes},
        "timing_s": {"acquisition_live": round(t_acq, 2), "index_build_and_publish": round(t_index, 3)},
        "reference": "Shapely 2 STRtree intersects, planar lon/lat, closed sets",
        "metric_notes": "precision/recall are null when the denominator is 0; latency is in-process search() after the store is warm",
        "seed": args.seed,
        "results": results,
        "false_negatives": false_negatives,
        "env": {
            "python": platform.python_version(),
            "h3": h3.versions()["python"],
            "shapely": shapely.__version__,
            "machine": platform.machine(),
        },
    }
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / f"eval_{d.uuid[:8]}_res{store.policy.resolution}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("feature_count", "index", "timing_s", "results")}, indent=2))
    print(f"false negatives: {len(false_negatives)}; written {path}")


if __name__ == "__main__":
    main()
