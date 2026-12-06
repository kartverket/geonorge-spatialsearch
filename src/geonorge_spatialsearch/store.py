"""SQLite occupancy store: dataset registry, snapshots and cell-first occupancy.

Lifecycle rules (AGENTS.md "Index storage and lifecycle"):

* A snapshot is written and validated inside one transaction and only then made
  active; on any error the transaction rolls back and the previous active
  snapshot is untouched.
* The latest attempt status is stored separately from the active snapshot.
* An empty successful snapshot (cell_count = 0) differs from "no snapshot".
* The store is bound to one index scheme/resolution/method; mismatches are rejected.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .cells import INDEX_SCHEME, METHOD_VERSION, CellPolicy
from .config import DatasetConfig

SCHEMA = """
CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS datasets (
    uuid TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    metadata_url TEXT,
    owner TEXT,
    license TEXT,
    eligibility TEXT NOT NULL,
    synthetic INTEGER NOT NULL DEFAULT 0,
    acquisition_json TEXT NOT NULL,
    declared_scope_json TEXT NOT NULL,
    latest_attempt_status TEXT,
    latest_attempt_started_at TEXT,
    latest_attempt_finished_at TEXT,
    latest_attempt_error TEXT,
    active_snapshot_id INTEGER REFERENCES snapshots(id)
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset_uuid TEXT NOT NULL REFERENCES datasets(uuid),
    index_scheme TEXT NOT NULL,
    resolution INTEGER NOT NULL,
    method_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    source_retrieved_at TEXT,
    source_updated_at TEXT,
    scope_json TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    stats_json TEXT NOT NULL,
    cell_count INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('staging', 'active', 'superseded'))
);
CREATE TABLE IF NOT EXISTS occupancy (
    cell_id TEXT NOT NULL,
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    PRIMARY KEY (cell_id, snapshot_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS occupancy_by_snapshot ON occupancy (snapshot_id);
"""


# CROSS JOIN fixes SQLite's join order: probe occupancy by its (cell_id, ...) primary key
# for each query cell. With a plain JOIN the planner chose to scan all occupancy rows
# (measured 6.9 ms vs 0.02 ms for one query cell against a 100k-cell snapshot).
LOOKUP_SQL = """SELECT d.uuid, o.cell_id FROM q
    CROSS JOIN occupancy o ON o.cell_id = q.cell_id
    JOIN datasets d ON d.active_snapshot_id = o.snapshot_id"""


# One primary-key range scan per parent cell (descendant id range, see cells.descendant_range).
RANGE_SQL = """SELECT r.parent, d.uuid, COUNT(*) FROM r
    CROSS JOIN occupancy o ON o.cell_id BETWEEN r.lo AND r.hi
    JOIN datasets d ON d.active_snapshot_id = o.snapshot_id
    GROUP BY r.parent, d.uuid"""


class IndexMismatchError(RuntimeError):
    pass


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class SnapshotInput:
    dataset_uuid: str
    cells: frozenset[str]
    policy: CellPolicy
    scope: dict
    provenance: dict
    stats: dict
    source_retrieved_at: str | None = None
    source_updated_at: str | None = None


class Store:
    def __init__(self, path: str | Path, policy: CellPolicy | None = None, *, read_only: bool = False) -> None:
        """Open (and initialise) a store.

        A new store needs ``policy``. An existing store is bound to the policy it
        was created with; passing a different one raises ``IndexMismatchError``.
        ``read_only`` opens an existing store with SQLite ``mode=ro`` (no schema
        creation, registry sync or publishing possible); used for the shipped sample.
        """
        self.path = str(path)
        self.read_only = read_only
        if read_only and not Path(self.path).is_file():
            raise FileNotFoundError(f"read-only store {self.path} does not exist")
        with self._connect() as con:
            if not read_only:
                con.executescript(SCHEMA)
            meta = dict(con.execute("SELECT key, value FROM index_meta"))
            if not meta and read_only:
                raise IndexMismatchError(f"{self.path} has no index metadata")
            if not meta:
                if policy is None:
                    raise IndexMismatchError("new store requires a cell policy")
                con.executemany(
                    "INSERT INTO index_meta VALUES (?, ?)",
                    [
                        ("index_scheme", INDEX_SCHEME),
                        ("resolution", str(policy.resolution)),
                        ("method_version", METHOD_VERSION),
                        ("epsilon_deg", repr(policy.epsilon_deg)),
                    ],
                )
                meta = dict(con.execute("SELECT key, value FROM index_meta"))
        self.policy = CellPolicy(int(meta["resolution"]), float(meta["epsilon_deg"]))
        if meta["index_scheme"] != INDEX_SCHEME or meta["method_version"] != METHOD_VERSION:
            raise IndexMismatchError(f"store uses {meta}, code uses {INDEX_SCHEME}/{METHOD_VERSION}")
        if policy is not None and policy != self.policy:
            raise IndexMismatchError(f"store policy {self.policy} differs from requested {policy}")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self.read_only:
            uri = f"{Path(self.path).resolve().as_uri()}?mode=ro"
            con = sqlite3.connect(uri, uri=True, isolation_level=None)
            con.execute("PRAGMA temp_store = MEMORY")  # lookup temp tables; no writable dir needed
        else:
            con = sqlite3.connect(self.path, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
        finally:
            con.close()

    # -- registry -----------------------------------------------------------------

    def sync_registry(self, datasets: Iterable[DatasetConfig]) -> None:
        """Insert/update descriptive registry fields. Never touches index state."""
        with self._connect() as con:
            con.execute("BEGIN")
            for d in datasets:
                con.execute(
                    """INSERT INTO datasets (uuid, title, metadata_url, owner, license, eligibility,
                           synthetic, acquisition_json, declared_scope_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(uuid) DO UPDATE SET title=excluded.title,
                           metadata_url=excluded.metadata_url, owner=excluded.owner,
                           license=excluded.license, eligibility=excluded.eligibility,
                           synthetic=excluded.synthetic, acquisition_json=excluded.acquisition_json,
                           declared_scope_json=excluded.declared_scope_json""",
                    (
                        d.uuid, d.title, d.metadata_url, d.owner, d.license, d.eligibility,
                        int(d.synthetic), json.dumps(d.acquisition, sort_keys=True),
                        json.dumps(d.scope, sort_keys=True),
                    ),
                )
            con.execute("COMMIT")

    def record_attempt_start(self, uuid: str) -> str:
        now = utcnow()
        with self._connect() as con:
            cur = con.execute(
                """UPDATE datasets SET latest_attempt_status='running', latest_attempt_started_at=?,
                       latest_attempt_finished_at=NULL, latest_attempt_error=NULL WHERE uuid=?""",
                (now, uuid),
            )
            if cur.rowcount != 1:
                raise KeyError(f"dataset {uuid} not in registry")
        return now

    def record_attempt_failure(self, uuid: str, status: str, error: str) -> None:
        with self._connect() as con:
            con.execute(
                """UPDATE datasets SET latest_attempt_status=?, latest_attempt_finished_at=?,
                       latest_attempt_error=? WHERE uuid=?""",
                (status, utcnow(), error[:2000], uuid),
            )

    # -- publishing -----------------------------------------------------------------

    def publish_snapshot(self, snap: SnapshotInput) -> int:
        """Write, validate and activate a snapshot atomically. Returns its id."""
        if snap.policy != self.policy:
            raise IndexMismatchError(f"snapshot policy {snap.policy} differs from store policy {self.policy}")
        cells = sorted(snap.cells)
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                row = con.execute("SELECT active_snapshot_id FROM datasets WHERE uuid=?", (snap.dataset_uuid,)).fetchone()
                if row is None:
                    raise KeyError(f"dataset {snap.dataset_uuid} not in registry")
                previous = row["active_snapshot_id"]
                sid = con.execute(
                    """INSERT INTO snapshots (dataset_uuid, index_scheme, resolution, method_version,
                           created_at, source_retrieved_at, source_updated_at, scope_json,
                           provenance_json, stats_json, cell_count, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'staging')""",
                    (
                        snap.dataset_uuid, INDEX_SCHEME, snap.policy.resolution, METHOD_VERSION,
                        utcnow(), snap.source_retrieved_at, snap.source_updated_at,
                        json.dumps(snap.scope, sort_keys=True), json.dumps(snap.provenance, sort_keys=True),
                        json.dumps(snap.stats, sort_keys=True), len(cells),
                    ),
                ).lastrowid
                con.executemany("INSERT INTO occupancy (cell_id, snapshot_id) VALUES (?, ?)", ((c, sid) for c in cells))
                self._validate_staged(con, sid, len(cells))
                if previous is not None:
                    con.execute("DELETE FROM occupancy WHERE snapshot_id=?", (previous,))
                    con.execute("UPDATE snapshots SET status='superseded' WHERE id=?", (previous,))
                con.execute("UPDATE snapshots SET status='active' WHERE id=?", (sid,))
                con.execute(
                    """UPDATE datasets SET active_snapshot_id=?, latest_attempt_status='succeeded',
                           latest_attempt_finished_at=?, latest_attempt_error=NULL WHERE uuid=?""",
                    (sid, utcnow(), snap.dataset_uuid),
                )
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
        return sid

    def _validate_staged(self, con: sqlite3.Connection, sid: int, expected: int) -> None:
        n = con.execute("SELECT COUNT(*) FROM occupancy WHERE snapshot_id=?", (sid,)).fetchone()[0]
        if n != expected:
            raise RuntimeError(f"staged snapshot {sid} has {n} cells, expected {expected}")

    # -- reading ---------------------------------------------------------------------

    def datasets(self) -> list[dict]:
        with self._connect() as con:
            rows = con.execute(
                """SELECT d.*, s.created_at AS snapshot_created_at, s.source_retrieved_at,
                          s.source_updated_at, s.scope_json, s.cell_count, s.resolution,
                          s.provenance_json, s.stats_json
                   FROM datasets d LEFT JOIN snapshots s ON s.id = d.active_snapshot_id
                   ORDER BY d.uuid"""
            ).fetchall()
        return [self._dataset_row(r) for r in rows]

    @staticmethod
    def _dataset_row(r: sqlite3.Row) -> dict:
        snapshot = None
        if r["active_snapshot_id"] is not None:
            snapshot = {
                "id": r["active_snapshot_id"],
                "created_at": r["snapshot_created_at"],
                "source_retrieved_at": r["source_retrieved_at"],
                "source_updated_at": r["source_updated_at"],
                "scope": json.loads(r["scope_json"]),
                "cell_count": r["cell_count"],
                "resolution": r["resolution"],
                "provenance": json.loads(r["provenance_json"]),
                "stats": json.loads(r["stats_json"]),
            }
        return {
            "uuid": r["uuid"],
            "title": r["title"],
            "metadata_url": r["metadata_url"],
            "owner": r["owner"],
            "license": r["license"],
            "eligibility": r["eligibility"],
            "synthetic": bool(r["synthetic"]),
            "declared_scope": json.loads(r["declared_scope_json"]),
            "latest_attempt": {
                "status": r["latest_attempt_status"],
                "started_at": r["latest_attempt_started_at"],
                "finished_at": r["latest_attempt_finished_at"],
                "error": r["latest_attempt_error"],
            },
            "active_snapshot": snapshot,
        }

    def snapshot_cells(self, snapshot_id: int) -> set[str]:
        with self._connect() as con:
            return {r[0] for r in con.execute("SELECT cell_id FROM occupancy WHERE snapshot_id=?", (snapshot_id,))}

    def lookup_ranges(self, ranges: Iterable[tuple[str, str, str]]) -> dict[str, dict[str, int]]:
        """(parent, lo, hi) id ranges -> {parent: {dataset uuid: occupied cells in range}}."""
        with self._connect() as con:
            con.execute("CREATE TEMP TABLE r (parent TEXT PRIMARY KEY, lo TEXT NOT NULL, hi TEXT NOT NULL) WITHOUT ROWID")
            con.executemany("INSERT OR IGNORE INTO r VALUES (?, ?, ?)", ranges)
            rows = con.execute(RANGE_SQL).fetchall()
        out: dict[str, dict[str, int]] = {}
        for parent, uuid, n in rows:
            out.setdefault(parent, {})[uuid] = n
        return out

    def lookup(self, cells: Iterable[str]) -> dict[str, set[str]]:
        """Map dataset UUID -> matching query cells, using active snapshots only."""
        with self._connect() as con:
            con.execute("CREATE TEMP TABLE q (cell_id TEXT PRIMARY KEY) WITHOUT ROWID")
            con.executemany("INSERT OR IGNORE INTO q VALUES (?)", ((c,) for c in cells))
            rows = con.execute(LOOKUP_SQL).fetchall()
        out: dict[str, set[str]] = {}
        for uuid, cell in rows:
            out.setdefault(uuid, set()).add(cell)
        return out
