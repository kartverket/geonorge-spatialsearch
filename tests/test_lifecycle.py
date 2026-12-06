import sqlite3
from dataclasses import replace

import pytest

from geonorge_spatialsearch.acquisition import AcquisitionError, Extraction
from geonorge_spatialsearch.cells import CellPolicy
from geonorge_spatialsearch.indexer import refresh_dataset
from geonorge_spatialsearch.store import IndexMismatchError, SnapshotInput, Store

UUID_POINTS = "00000000-0000-4000-8000-000000000001"


def extraction(geoms, complete=True, crs="OGC:CRS84"):
    return Extraction(
        features=[(f"f{i}", g) for i, g in enumerate(geoms)],
        crs=crs,
        axis_order="xy",
        scope={"type": "full"},
        provenance={"mechanism": "test", "retrieved_at": "2026-01-01T00:00:00+00:00"},
        complete=complete,
    )


PT_A = {"type": "Point", "coordinates": [10.40, 63.43]}
PT_B = {"type": "Point", "coordinates": [10.50, 63.45]}


def refresh(store, config, ex_or_exc, uuid=UUID_POINTS):
    def fn(_):
        if isinstance(ex_or_exc, Exception):
            raise ex_or_exc
        return ex_or_exc

    return refresh_dataset(store, config.dataset(uuid), config, acquire_fn=fn)


def active(store, uuid=UUID_POINTS):
    return next(d for d in store.datasets() if d["uuid"] == uuid)


def test_publish_and_repeat_import_is_idempotent(store, config):
    first = refresh(store, config, extraction([PT_A, PT_B, PT_A]))
    assert first.status == "succeeded"
    cells1 = store.snapshot_cells(first.snapshot_id)
    assert len(cells1) == 2  # duplicate point counted once
    second = refresh(store, config, extraction([PT_A, PT_B, PT_A]))
    assert store.snapshot_cells(second.snapshot_id) == cells1
    assert store.snapshot_cells(first.snapshot_id) == set()  # superseded rows removed
    d = active(store)
    assert d["active_snapshot"]["id"] == second.snapshot_id and d["latest_attempt"]["status"] == "succeeded"
    with sqlite3.connect(store.path) as con:
        statuses = dict(con.execute("SELECT id, status FROM snapshots WHERE dataset_uuid=?", (UUID_POINTS,)))
        assert statuses == {first.snapshot_id: "superseded", second.snapshot_id: "active"}
        assert con.execute("SELECT COUNT(*) FROM occupancy").fetchone()[0] == 2


@pytest.mark.parametrize(
    "bad",
    [
        AcquisitionError("page 3 timed out"),
        extraction([PT_A], complete=False),
        extraction([PT_A, {"type": "Point", "coordinates": [63.43, 10.40]}]),  # swapped axes
        extraction([{"type": "Polygon", "coordinates": [[[1, 2]]]}]),  # unparsable
    ],
)
def test_failed_refresh_keeps_previous_snapshot(store, config, bad):
    ok = refresh(store, config, extraction([PT_A]))
    out = refresh(store, config, bad)
    assert out.status == "failed" and out.error
    d = active(store)
    assert d["active_snapshot"]["id"] == ok.snapshot_id
    assert d["latest_attempt"]["status"] == "failed" and d["latest_attempt"]["error"]
    assert len(store.snapshot_cells(ok.snapshot_id)) == 1


def test_failure_during_publish_rolls_back(store, config, monkeypatch):
    ok = refresh(store, config, extraction([PT_A]))

    def boom(*a, **k):
        raise RuntimeError("validation failed")

    monkeypatch.setattr(Store, "_validate_staged", boom)
    out = refresh(store, config, extraction([PT_A, PT_B]))
    assert out.status == "failed"
    assert active(store)["active_snapshot"]["id"] == ok.snapshot_id
    assert len(store.snapshot_cells(ok.snapshot_id)) == 1
    with sqlite3.connect(store.path) as con:
        assert con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1  # staging rolled back


def test_empty_success_differs_from_missing_and_failed(store, config):
    out = refresh(store, config, extraction([None]), uuid="00000000-0000-4000-8000-000000000004")
    assert out.status == "succeeded" and out.stats["features_without_geometry"] == 1
    empty = active(store, "00000000-0000-4000-8000-000000000004")
    assert empty["active_snapshot"]["cell_count"] == 0
    never = active(store, "00000000-0000-4000-8000-000000000003")
    assert never["active_snapshot"] is None and never["latest_attempt"]["status"] is None


def test_ineligible_dataset_refused(store, config):
    d = replace(config.dataset(UUID_POINTS), eligibility="unverified")
    out = refresh_dataset(store, d, config, acquire_fn=lambda _: pytest.fail("must not acquire"))
    assert out.status == "refused"
    assert active(store)["latest_attempt"]["status"] == "refused"


def test_resolution_mismatch_rejected(store, config):
    with pytest.raises(IndexMismatchError):
        Store(store.path, CellPolicy(9))
    with pytest.raises(IndexMismatchError):
        store.publish_snapshot(
            SnapshotInput(UUID_POINTS, frozenset(), CellPolicy(9), {"type": "full"}, {}, {})
        )
    assert Store(store.path).policy == config.policy  # reopen without policy uses stored one


def test_part_that_becomes_empty_fails_refresh_unless_allowed(store, config):
    def ex(parts):
        e = extraction([PT_A] * sum(parts.values()))
        e.part_counts = parts
        return e

    ok = refresh(store, config, ex({"a": 1, "b": 1}))
    other_mechanism = ex({"c": 2})
    other_mechanism.provenance = {**other_mechanism.provenance, "mechanism": "other"}
    assert refresh(store, config, other_mechanism).status == "succeeded"  # different part names are not drops
    ok = refresh(store, config, ex({"a": 1, "b": 1}))
    out = refresh(store, config, ex({"a": 2, "b": 0}))
    assert out.status == "failed" and "b (1 -> 0)" in out.error
    assert active(store)["active_snapshot"]["id"] == ok.snapshot_id
    allowed = refresh_dataset(store, config.dataset(UUID_POINTS), config, acquire_fn=lambda _: ex({"a": 2, "b": 0}), allow_part_drops=True)
    assert allowed.status == "succeeded"


def test_filter_to_scope_keeps_only_features_intersecting_scope(store, config):
    inside = {"type": "Polygon", "coordinates": [[[10.39, 63.42], [10.41, 63.42], [10.41, 63.43], [10.39, 63.42]]]}
    crossing = {"type": "LineString", "coordinates": [[10.55, 63.45], [10.70, 63.45]]}
    outside = {"type": "Point", "coordinates": [11.0, 63.6]}
    e = extraction([inside, crossing, outside])
    e.scope = {"type": "bbox", "bbox": [10.2, 63.35, 10.6, 63.48]}
    e.filter_to_scope = True
    out = refresh(store, config, e)
    assert out.stats["features_outside_scope_skipped"] == 1 and out.stats["feature_count"] == 3
    import h3

    assert h3.latlng_to_cell(63.6, 11.0, 8) not in store.snapshot_cells(out.snapshot_id)
    assert h3.latlng_to_cell(63.45, 10.68, 8) in store.snapshot_cells(out.snapshot_id)  # crossing line kept whole


def test_lookup_probes_occupancy_by_cell_primary_key(store, config):
    from geonorge_spatialsearch.store import LOOKUP_SQL

    refresh(store, config, extraction([PT_A, PT_B]))
    with sqlite3.connect(store.path) as con:
        con.execute("CREATE TEMP TABLE q (cell_id TEXT PRIMARY KEY) WITHOUT ROWID")
        plan = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + LOOKUP_SQL)]
    assert any(step.startswith("SEARCH o USING PRIMARY KEY (cell_id=?)") for step in plan), plan
    assert not any(step.startswith("SCAN o") for step in plan), plan


def test_range_lookup_uses_primary_key_range(store, config):
    from geonorge_spatialsearch.store import RANGE_SQL

    with sqlite3.connect(store.path) as con:
        con.execute("CREATE TEMP TABLE r (parent TEXT PRIMARY KEY, lo TEXT NOT NULL, hi TEXT NOT NULL) WITHOUT ROWID")
        plan = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + RANGE_SQL)]
    assert any(step.startswith("SEARCH o USING PRIMARY KEY (cell_id>? AND cell_id<?)") for step in plan), plan


def test_read_only_store_serves_but_cannot_change(store, config, tmp_path):
    import hashlib

    from geonorge_spatialsearch.search import search

    refresh(store, config, extraction([PT_A]))
    digest = hashlib.sha256(open(store.path, "rb").read()).hexdigest()
    ro = Store(store.path, read_only=True)
    q = {"type": "Polygon", "coordinates": [[[10.39, 63.42], [10.41, 63.42], [10.41, 63.44], [10.39, 63.42]]]}
    assert UUID_POINTS in [c["uuid"] for c in search(ro, q, config.region, config.limits)["candidates"]]
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ro.sync_registry(config.datasets)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ro.publish_snapshot(SnapshotInput(UUID_POINTS, frozenset(), ro.policy, {"type": "full"}, {}, {}))
    assert hashlib.sha256(open(store.path, "rb").read()).hexdigest() == digest
    with pytest.raises(FileNotFoundError):
        Store(tmp_path / "missing.sqlite", read_only=True)
