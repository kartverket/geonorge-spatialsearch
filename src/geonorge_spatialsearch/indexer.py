"""Offline index production: extraction -> normalised geometry -> cells -> snapshot."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from .acquisition import Extraction, acquire
from .cells import CellPolicy, UnsupportedGeometryError, cover
from .config import Config, DatasetConfig
from .geometry import GeometryError, Region, SourceTransform, normalize_source_geometry
from .store import SnapshotInput, Store


class IndexBuildError(RuntimeError):
    pass


@dataclass
class BuildResult:
    cells: frozenset[str]
    stats: dict


def build_cells(extraction: Extraction, policy: CellPolicy, region: Region) -> BuildResult:
    """Union of cells over all features. Any feature that cannot be normalised or
    covered aborts the build; nothing is silently dropped."""
    if not extraction.complete:
        raise IndexBuildError("extraction is incomplete; refusing to build a snapshot")
    t0 = time.perf_counter()
    transform = SourceTransform(extraction.crs, extraction.axis_order)
    cells: set[str] = set()
    types: Counter[str] = Counter()
    repairs: list[str] = []
    errors: list[str] = []
    no_geometry = 0
    for fid, gj in extraction.features:
        try:
            norm = normalize_source_geometry(gj, transform, region)
            if norm.geometry is None:
                no_geometry += 1
                continue
            if norm.repair_note:
                repairs.append(f"{fid}: {norm.repair_note}")
            types[norm.geometry.geom_type] += 1
            cells |= cover(norm.geometry, policy)
        except (GeometryError, UnsupportedGeometryError) as exc:
            errors.append(f"{fid}: {exc}")
    if errors:
        head = "; ".join(errors[:5])
        raise IndexBuildError(f"{len(errors)} feature(s) failed: {head}")
    stats = {
        "feature_count": len(extraction.features),
        "features_without_geometry": no_geometry,
        "geometry_types": dict(sorted(types.items())),
        "repaired_count": len(repairs),
        "repairs": repairs[:50],
        "advertised_count": extraction.advertised_count,
        "warnings": list(extraction.warnings),
        "cell_count": len(cells),
        "build_seconds": round(time.perf_counter() - t0, 3),
    }
    return BuildResult(frozenset(cells), stats)


@dataclass
class RefreshOutcome:
    uuid: str
    status: str
    snapshot_id: int | None = None
    error: str | None = None
    stats: dict | None = None


def refresh_dataset(
    store: Store,
    dataset: DatasetConfig,
    config: Config,
    acquire_fn: Callable[[DatasetConfig], Extraction] | None = None,
) -> RefreshOutcome:
    """Acquire, build and publish one dataset. A failure is recorded as the latest
    attempt and leaves any previously active snapshot in place."""
    if not dataset.indexable:
        msg = f"eligibility is {dataset.eligibility!r}; only {sorted({'open', 'synthetic'})} may be indexed"
        store.record_attempt_failure(dataset.uuid, "refused", msg)
        return RefreshOutcome(dataset.uuid, "refused", error=msg)
    store.record_attempt_start(dataset.uuid)
    try:
        if acquire_fn is None:
            extraction = acquire(dataset.acquisition, dataset.scope, config.base_dir)
        else:
            extraction = acquire_fn(dataset)
        result = build_cells(extraction, store.policy, config.region)
        sid = store.publish_snapshot(
            SnapshotInput(
                dataset_uuid=dataset.uuid,
                cells=result.cells,
                policy=store.policy,
                scope=extraction.scope,
                provenance={
                    **extraction.provenance,
                    "dataset_metadata_url": dataset.metadata_url,
                    "license": dataset.license,
                },
                stats=result.stats,
                source_retrieved_at=extraction.provenance.get("retrieved_at"),
                source_updated_at=extraction.provenance.get("source_updated_at"),
            )
        )
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        store.record_attempt_failure(dataset.uuid, "failed", msg)
        return RefreshOutcome(dataset.uuid, "failed", error=msg)
    return RefreshOutcome(dataset.uuid, "succeeded", snapshot_id=sid, stats=result.stats)
