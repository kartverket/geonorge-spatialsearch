"""Dataset-level evaluation on fixed, named representative search polygons.

For every polygon and every curated dataset:
  reference positive = >= 1 acquired source feature intersects the polygon (Shapely,
                       planar lon/lat, closed sets: boundary contact counts)
  index positive     = the dataset is returned as a candidate by search()

All sources are acquired once; the res-8 and res-9 indexes are built from those same
extractions, so the reference and the index see identical features. Polygons lie inside
the Trondheim pilot bbox, so every dataset's indexed scope covers them.

Run (live acquisition, ~80 MB download, a few minutes):
  uv run python experiments/eval_representative.py
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import h3
import shapely
from shapely.geometry import box, mapping

from geonorge_spatialsearch.acquisition import acquire
from geonorge_spatialsearch.cells import CellPolicy
from geonorge_spatialsearch.config import load_config
from geonorge_spatialsearch.geometry import SourceTransform, normalize_source_geometry
from geonorge_spatialsearch.indexer import refresh_dataset
from geonorge_spatialsearch.search import search
from geonorge_spatialsearch.store import Store

ROOT = Path(__file__).resolve().parent.parent

# (name, size class, lon/lat bbox). Hand-picked places in Trondheim; sizes approximate.
POLYGONS = [
    ("site_brattora", "site", (10.3985, 63.4365, 10.4015, 63.4374)),  # ~150 x 100 m
    ("site_moholt", "site", (10.4315, 63.4105, 10.4345, 63.4114)),
    ("site_byasen", "site", (10.3535, 63.4055, 10.3565, 63.4064)),
    ("local_lade", "local", (10.430, 63.440, 10.460, 63.452)),  # ~1.5 x 1.3 km
    ("local_midtbyen", "local", (10.385, 63.425, 10.410, 63.436)),
    ("local_bymarka", "local", (10.250, 63.400, 10.280, 63.415)),
    ("larger_city", "larger", (10.30, 63.39, 10.50, 63.45)),  # ~10 x 7 km
    ("larger_east", "larger", (10.45, 63.36, 10.60, 63.44)),
]


def ratio(num: int, den: int):
    return None if den == 0 else round(num / den, 4)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config" / "datasets.yaml"))
    ap.add_argument("--resolutions", type=int, nargs="+", default=[8, 9])
    ap.add_argument("--out", default=str(ROOT / "experiments" / "results" / "representative.json"))
    args = ap.parse_args()
    cfg = load_config(args.config)
    pilot = box(10.2, 63.35, 10.6, 63.48)
    assert all(pilot.contains(box(*b)) for _, _, b in POLYGONS)

    extractions, trees, acq_s = {}, {}, {}
    for d in cfg.datasets:
        t0 = time.perf_counter()
        ex = acquire(d.acquisition, d.scope, cfg.base_dir, d.uuid)
        acq_s[d.uuid] = round(time.perf_counter() - t0, 2)
        t = SourceTransform(ex.crs, ex.axis_order)
        geoms = [normalize_source_geometry(g, t, cfg.region).geometry for _, g in ex.features]
        extractions[d.uuid] = ex
        trees[d.uuid] = shapely.STRtree([g for g in geoms if g is not None])
        print(f"acquired {d.title}: {len(ex.features)} features in {acq_s[d.uuid]} s", flush=True)

    runs = {}
    for res in args.resolutions:
        cfg.policy = CellPolicy(res)
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "eval.sqlite", cfg.policy)
            store.sync_registry(cfg.datasets)
            build_s = {}
            for d in cfg.datasets:
                t0 = time.perf_counter()
                out = refresh_dataset(store, d, cfg, acquire_fn=lambda _, ex=extractions[d.uuid]: ex)
                build_s[d.uuid] = round(time.perf_counter() - t0, 2)
                assert out.status == "succeeded", out.error
            db_bytes = (Path(tmp) / "eval.sqlite").stat().st_size
            rows = []
            for name, size, bbox in POLYGONS:
                geom = mapping(box(*bbox))
                t0 = time.perf_counter()
                result = search(store, geom, cfg.region, cfg.limits)
                first_ms = (time.perf_counter() - t0) * 1000
                warm = []
                for _ in range(10):
                    t0 = time.perf_counter()
                    search(store, geom, cfg.region, cfg.limits)
                    warm.append((time.perf_counter() - t0) * 1000)
                cand = {c["uuid"]: c["matching_cell_count"] for c in result["candidates"]}
                unknown = {u["uuid"] for u in result["unknown"]}
                for d in cfg.datasets:
                    n_ref = len(trees[d.uuid].query(box(*bbox), predicate="intersects"))
                    rows.append({
                        "polygon": name, "size": size, "dataset": d.title, "uuid": d.uuid,
                        "reference_features": n_ref, "reference_positive": n_ref > 0,
                        "candidate": d.uuid in cand, "unknown": d.uuid in unknown,
                        "matching_cells": cand.get(d.uuid, 0), "query_cells": result["query"]["cell_count"],
                        "latency_ms_first": round(first_ms, 2), "latency_ms_warm_median": round(statistics.median(warm), 2),
                    })
            summary = {}
            for size in ("site", "local", "larger", "all"):
                sel = [r for r in rows if size == "all" or r["size"] == size]
                tp = sum(r["candidate"] and r["reference_positive"] for r in sel)
                fp = sum(r["candidate"] and not r["reference_positive"] for r in sel)
                fn = sum(not r["candidate"] and r["reference_positive"] for r in sel)
                tn = sum(not r["candidate"] and not r["reference_positive"] for r in sel)
                summary[size] = {"decisions": len(sel), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                                 "unknown": sum(r["unknown"] for r in sel),
                                 "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn)}
            runs[str(res)] = {"build_seconds": build_s, "sqlite_bytes": db_bytes, "rows": rows, "summary": summary,
                              "index": cfg.policy.describe()}
            print(f"res {res}: {json.dumps(summary)}", flush=True)

    report = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "polygons": [{"name": n, "size": s, "bbox_lonlat": list(b)} for n, s, b in POLYGONS],
        "datasets": {
            d.uuid: {"title": d.title, "features": len(extractions[d.uuid].features),
                     "acquisition_seconds": acq_s[d.uuid],
                     "source": {k: extractions[d.uuid].provenance.get(k) for k in ("mechanism", "source", "retrieved_at", "source_updated_at")}}
            for d in cfg.datasets
        },
        "reference": "Shapely 2 STRtree intersects on the same normalised features, planar lon/lat, closed sets",
        "metric_notes": "dataset-level decisions per polygon; precision/recall null when the denominator is 0; "
                        "latency = in-process search() over the 4-dataset store, first call and warm median of 10",
        "runs": runs,
        "env": {"python": platform.python_version(), "h3": h3.versions()["python"], "shapely": shapely.__version__,
                "machine": platform.machine()},
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"written {args.out}")


if __name__ == "__main__":
    main()
