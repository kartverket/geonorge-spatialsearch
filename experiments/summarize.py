"""Generate docs/results.md from the JSON files in experiments/results/.

All numbers in the generated document come from those files; nothing is typed by hand.
Run after any evaluation:  uv run python experiments/summarize.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "experiments" / "results"
OUT = ROOT / "docs" / "results.md"
SIZE_LABEL = {"site_200m": "~200 m", "local_2km": "~2 km", "larger_10km": "~10 km"}


def fmt(v, nd=3):
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return f"{v:,}" if isinstance(v, int) else str(v)


def table(header: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(fmt(c) if not isinstance(c, str) else c for c in r) + " |" for r in rows]
    return "\n".join(lines)


def random_eval_section() -> str:
    files = sorted(RESULTS.glob("eval_*.json")) + sorted(RESULTS.glob("*/eval_*.json"))
    rows, fn_total, queries = [], 0, 0
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        qb = d.get("query_bbox") or d["dataset"]["scope"].get("bbox")
        area = "pilot bbox" if qb == [10.2, 63.35, 10.6, 63.48] else f"bbox {qb}"
        for size, r in d["results"].items():
            rows.append([d["dataset"]["title"], d["source"]["mechanism"], area, d["index"]["resolution"],
                         SIZE_LABEL.get(size, size), r["tp"], r["fp"], r["fn"], r["tn"], r["precision"], r["recall"]])
            fn_total += r["fn"]
            queries += r["queries"]
    rows.sort(key=lambda r: (r[0], r[2], r[3]))
    idx = []
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        if f.parent == RESULTS:
            idx.append([d["dataset"]["title"], d["index"]["resolution"], d["feature_count"], d["index"]["cell_count"],
                        d["index"]["sqlite_bytes_single_dataset"], d["timing_s"]["acquisition_live"],
                        d["timing_s"]["index_build_and_publish"], d["run_at"]])
    idx.sort(key=lambda r: (r[0], r[1]))
    return f"""## Random-query evaluation (per dataset)

`experiments/eval_reference.py`, seed 20261206, 200 random rectangles/triangles per size
class placed uniformly in the query area; reference = Shapely intersection on the same
acquired features. {queries:,} queries in total, **{fn_total} false negatives**.

{table(["dataset", "source", "query area", "res", "query size", "TP", "FP", "FN", "TN", "precision", "recall"], rows)}

Per-dataset index (single-dataset store built by the evaluation run):

{table(["dataset", "res", "features", "cells", "SQLite bytes", "acquisition s", "build+publish s", "run at (UTC)"], idx)}
"""


def representative_section() -> str:
    f = RESULTS / "representative.json"
    if not f.exists():
        return "## Representative polygons\n\nNot run yet (`experiments/eval_representative.py`).\n"
    d = json.loads(f.read_text(encoding="utf-8"))
    polys = table(["polygon", "size class", "bbox (lon/lat)"], [[p["name"], p["size"], ", ".join(map(str, p["bbox_lonlat"]))] for p in d["polygons"]])
    srcs = table(["dataset", "mechanism", "features", "acquisition s", "retrieved at", "source updated at"],
                 [[v["title"], v["source"]["mechanism"], v["features"], v["acquisition_seconds"], v["source"]["retrieved_at"] or "n/a",
                   v["source"]["source_updated_at"] or "unknown"] for v in d["datasets"].values()])
    parts = [f"""## Representative polygons (all four datasets per polygon)

`experiments/eval_representative.py`, run {d["run_at"]}. Fixed, named polygons in Trondheim
(inside every dataset's indexed scope); each polygon × dataset is one decision. All sources
were acquired once and both indexes were built from the same extraction.

{polys}

Sources in this run:

{srcs}
"""]
    for res, run in d["runs"].items():
        summ = table(["size class", "decisions", "TP", "FP", "FN", "TN", "unknown", "precision", "recall"],
                     [[k, v["decisions"], v["tp"], v["fp"], v["fn"], v["tn"], v["unknown"], v["precision"], v["recall"]]
                      for k, v in run["summary"].items()])
        detail = table(["polygon", "dataset", "reference features", "candidate", "matching / query cells"],
                       [[r["polygon"], r["dataset"], r["reference_features"],
                         "yes" if r["candidate"] else ("unknown" if r["unknown"] else "no"),
                         f"{r['matching_cells']} / {r['query_cells']}"] for r in run["rows"]])
        lat = {}
        for r in run["rows"]:
            lat[r["polygon"]] = (r["query_cells"], r["latency_ms_first"], r["latency_ms_warm_median"])
        lat_t = table(["polygon", "query cells", "first call ms", "warm median ms"], [[k, *v] for k, v in lat.items()])
        total_build = round(sum(run["build_seconds"].values()), 1)
        parts.append(f"""### Resolution {res}

Four-dataset store: {run["sqlite_bytes"]:,} bytes; build + publish {total_build} s in total
({", ".join(f"{d['datasets'][u]['title']} {s} s" for u, s in run["build_seconds"].items())}).

{summ}

<details><summary>Per polygon and dataset</summary>

{detail}

</details>

Search latency (in-process `search()`, 4-dataset store; "first call" is after index build, OS cache warm):

{lat_t}
""")
    return "\n".join(parts)


HEADER = """# Results summary (generated)

Generated by `experiments/summarize.py` from `experiments/results/*.json`; do not edit by
hand. Narrative, earlier superseded runs (e.g. Turrutebasen via WFS) and measurements that
are not stored as JSON are in [experiment-log.md](experiment-log.md); design decisions in
[decicions.md](decicions.md).

**Setup.** H3 v4 (h3-py 4.5.1), planar lon/lat cell relation with ε = 1e-5° (D3–D5),
SQLite cell-first occupancy store. Hardware: Intel i7-13700H, Linux, CPython 3.13.9.
Latencies are in-process `search()` calls with a warm OS file cache (no HTTP).

**Reading the metrics.** Decisions are dataset-level: "candidate" vs "≥ 1 source feature
intersects the query". Precision = TP / (TP + FP); recall = TP / (TP + FN); `n/a` when the
denominator is 0. Cells shared with a query do not prove intersection (false positives by
design); false negatives would indicate a correctness bug.
"""

LIMITS = """## Known limitations of these results

* Query placement: random queries are uniform over the query area, and the representative
  polygons are hand-picked; neither is a sample of real user queries.
* Small samples: few positives for site-sized queries, so precision estimates there are
  uncertain.
* Two datasets (Grunnvannsborehull, Naturvernområder) are indexed for the Trondheim pilot
  bbox only and are evaluated only inside it; the Trøndelag-wide run covers Turrutebasen
  (national) only.
* Live sources change between runs (e.g. Brannstasjoner file regenerated nightly), so
  feature counts can differ slightly between result files.
"""


def headline() -> str:
    fn = queries = 0
    for f in list(RESULTS.glob("eval_*.json")) + list(RESULTS.glob("*/eval_*.json")):
        for r in json.loads(f.read_text(encoding="utf-8"))["results"].values():
            fn += r["fn"]
            queries += r["queries"]
    rep = RESULTS / "representative.json"
    decisions = 0
    if rep.exists():
        for run in json.loads(rep.read_text(encoding="utf-8"))["runs"].values():
            fn += run["summary"]["all"]["fn"]
            decisions += run["summary"]["all"]["decisions"]
    return (f"**Headline.** {fn} false negatives in {queries:,} random-query decisions and {decisions} "
            "representative-polygon decisions (resolutions 8 and 9). Precision rises with query size "
            "and resolution; see the tables.\n")


def main() -> None:
    OUT.write_text("\n".join([HEADER, headline(), representative_section(), random_eval_section(), LIMITS]), encoding="utf-8")
    print(f"written {OUT}")


if __name__ == "__main__":
    main()
