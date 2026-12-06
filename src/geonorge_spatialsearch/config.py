"""Dataset registry and settings loaded from YAML."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .cells import CellPolicy
from .geometry import Region

METADATA_URL_TEMPLATE = "https://kartkatalog.geonorge.no/metadata/{uuid}"
# Only these eligibility values may be acquired/indexed. Everything else (e.g.
# "unverified", "restricted") is refused by the indexer.
INDEXABLE_ELIGIBILITY = {"open", "synthetic"}


@dataclass(frozen=True)
class DatasetConfig:
    uuid: str
    title: str
    owner: str | None
    eligibility: str
    license: str | None
    acquisition: dict
    scope: dict
    metadata_url: str | None
    synthetic: bool = False
    geometry_types: tuple[str, ...] = ()

    @property
    def indexable(self) -> bool:
        return self.eligibility in INDEXABLE_ELIGIBILITY


@dataclass(frozen=True)
class SearchLimits:
    max_vertices: int = 10_000
    max_query_cells: int = 100_000
    max_view_cells: int = 20_000


@dataclass
class Config:
    datasets: list[DatasetConfig]
    policy: CellPolicy
    region: Region
    limits: SearchLimits
    base_dir: Path = field(default_factory=Path.cwd)

    def dataset(self, uuid: str) -> DatasetConfig:
        for d in self.datasets:
            if d.uuid == uuid:
                return d
        raise KeyError(uuid)


def _dataset(raw: dict) -> DatasetConfig:
    synthetic = bool(raw.get("synthetic", False))
    uuid = str(raw["uuid"])
    return DatasetConfig(
        uuid=uuid,
        title=raw.get("title") or raw["name"],
        owner=raw.get("owner"),
        eligibility=raw.get("eligibility", "unverified"),
        license=raw.get("license"),
        acquisition=dict(raw.get("acquisition") or {}),
        scope=dict(raw.get("scope") or {"type": "unknown"}),
        metadata_url=raw.get("metadata_url", None if synthetic else METADATA_URL_TEMPLATE.format(uuid=uuid)),
        synthetic=synthetic,
        geometry_types=tuple(raw.get("geometry_types") or ()),
    )


def load_config(path: str | Path) -> Config:
    path = Path(path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    settings = raw.get("settings") or {}
    datasets = [_dataset(d) for d in raw.get("datasets") or []]
    uuids = [d.uuid for d in datasets]
    if len(set(uuids)) != len(uuids):
        raise ValueError("duplicate dataset UUIDs in config")
    idx = settings.get("index") or {}
    policy = CellPolicy(resolution=int(idx.get("resolution", 8)))
    region = Region(*settings["region"]) if "region" in settings else Region()
    lim = settings.get("search") or {}
    limits = SearchLimits(**lim)
    return Config(datasets, policy, region, limits, base_dir=path.parent.resolve())
