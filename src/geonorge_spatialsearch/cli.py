"""Command line: ``gss index``, ``gss search``, ``gss serve``, ``gss openapi``."""

from __future__ import annotations

import argparse
import json
import os
import sys

from .config import load_config
from .indexer import refresh_dataset
from .search import QueryRejected, search
from .store import Store


def _store(args, config) -> Store:
    store = Store(args.db, config.policy)
    store.sync_registry(config.datasets)
    return store


def cmd_index(args) -> int:
    config = load_config(args.config)
    store = _store(args, config)
    targets = [config.dataset(u) for u in args.dataset] if args.dataset else config.datasets
    failed = 0
    for d in targets:
        out = refresh_dataset(store, d, config, allow_part_drops=args.allow_part_drops)
        line = {"uuid": d.uuid, "title": d.title, "status": out.status}
        if out.error:
            line["error"] = out.error
            failed += 1
        if out.stats:
            line.update(cells=out.stats["cell_count"], features=out.stats["feature_count"], seconds=out.stats["build_seconds"])
        print(json.dumps(line, ensure_ascii=False))
    return 1 if failed and args.strict else 0


def cmd_search(args) -> int:
    config = load_config(args.config)
    store = _store(args, config)
    with open(args.polygon, encoding="utf-8") as fh:
        doc = json.load(fh)
    geometry = doc.get("geometry", doc) if doc.get("type") == "Feature" else doc
    try:
        result = search(store, geometry, config.region, config.limits, include_matching_cells=args.cells)
    except QueryRejected as exc:
        print(f"query rejected: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_serve(args) -> int:
    import uvicorn

    from .api import app_from_config

    app = app_from_config(load_config(args.config), args.db, read_only=args.read_only)
    uvicorn.run(app, host=args.host, port=args.port, root_path=args.root_path)
    return 0


def cmd_openapi(args) -> int:
    from .api import app_from_config

    print(json.dumps(app_from_config(load_config(args.config), args.db).openapi(), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gss", description=__doc__)
    p.add_argument("--config", default="config/synthetic_datasets.yaml")
    p.add_argument("--db", default="data/index.sqlite")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("index", help="acquire and (re)index datasets")
    s.add_argument("--dataset", action="append", help="UUID (repeatable); default all")
    s.add_argument("--strict", action="store_true", help="exit 1 if any dataset failed")
    s.add_argument("--allow-part-drops", action="store_true", help="accept collections/feature types that became empty")
    s.set_defaults(fn=cmd_index)
    s = sub.add_parser("search", help="search with a GeoJSON polygon file")
    s.add_argument("polygon")
    s.add_argument("--cells", action="store_true", help="include matching cells")
    s.set_defaults(fn=cmd_search)
    s = sub.add_parser("serve", help="run the HTTP API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--read-only", action="store_true", help="serve an existing index without modifying it")
    s.add_argument("--root-path", default="", help="URL prefix when served behind a proxy (e.g. /api)")
    s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("openapi", help="print the OpenAPI document")
    s.set_defaults(fn=cmd_openapi)
    args = p.parse_args(argv)
    if not getattr(args, "read_only", False):
        os.makedirs(os.path.dirname(os.path.abspath(args.db)), exist_ok=True)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
