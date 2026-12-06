# Sample index: `real.sqlite`

A prebuilt occupancy store for the prototype, built with
`gss --config config/datasets.yaml --db data/real.sqlite index` on 2026-12-06. It contains
only H3 cell ids per dataset snapshot plus registry/provenance metadata; no source
geometries or attributes. It is baked into the Docker API image and served read-only.

| | |
|---|---|
| Index | H3 v4, resolution 8, method `h3-v4-planar-lonlat-dwithin-v1`, ε = 1e-5° |
| Size | 5.1 MB, 100 899 occupancy rows |
| Integrity | `SHA256SUMS` (checked by the Docker build) |

| Dataset (Geonorge UUID) | Source | Scope | Retrieved (UTC) | Source file updated | Cells |
|---|---|---|---|---|---|
| Grunnvannsborehull (82cd33ef-…) | NGU OGC API Features | Trondheim pilot bbox | 2026-12-06 01:24 | unknown | 205 |
| Brannstasjoner (0ccce81d-…) | Geonorge Download API, national GML | national | 2026-12-06 01:24 | 2026-12-06 01:18 | 638 |
| Naturvernområder (5857ec0a-…) | Miljødirektoratet Atom, Trøndelag GPKG | Trondheim pilot bbox | 2026-12-06 01:24 | 2026-12-04 01:40 | 52 |
| Turrutebasen (d1422d17-…) | Geonorge Download API, national GML | national | 2026-12-06 01:28 | 2026-12-03 06:08 | 100 004 |

The store also keeps one superseded snapshot record (the earlier Turrutebasen WFS import);
its cells were removed when the national file replaced it.

## Licences and attribution

The store is derived from open data. The cell occupancy is a derivative of:

* Grunnvannsborehull — © Norges geologiske undersøkelse (NGU), NLOD
* Brannstasjoner — © Direktoratet for samfunnssikkerhet og beredskap (DSB), NLOD 1.0
* Naturvernområder — © Miljødirektoratet, NLOD 2.0
* Turrutebasen — © Kartverket, CC BY 4.0

See [docs/sources.md](../docs/sources.md) for the verification record and licence links.

## Rebuilding

Rebuilding fetches live data, so the result will differ (sources change daily). After
rebuilding, update `SHA256SUMS` (`cd data && sha256sum real.sqlite > SHA256SUMS`) and this
file; the Docker build fails if the checksum does not match.
