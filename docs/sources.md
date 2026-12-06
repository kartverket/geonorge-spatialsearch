# Source verification record

Checked 2026-12-06 against the Geonorge catalogue API
(`https://kartkatalog.geonorge.no/api/getdata/<uuid>`) and the services themselves.
"Metadata" below means that API response. Values not found are marked unknown.

| Dataset | UUID | Owner (metadata) | Access | Licence (metadata) | Metadata `DateUpdated` |
|---|---|---|---|---|---|
| Brannstasjoner | 0ccce81d-a72e-46ca-8bd9-57b362376485 | Direktoratet for samfunnssikkerhet og beredskap | Åpne data (INSPIRE noLimitations) | NLOD 1.0 | 2026-12-05 |
| Turrutebasen | d1422d17-6d95-4ef1-96ab-8af31744dd63 | Kartverket | Åpne data | CC BY 4.0 | 2026-12-03 |
| Naturvernområder | 5857ec0a-8d2c-4cd8-baa2-0dc54ae213b4 | Miljødirektoratet | Åpne data | NLOD 2.0 | 2021-01-01 |
| Grunnvannsborehull | 82cd33ef-52dd-4c83-b2d6-e55a0941b33b | Norges geologiske undersøkelse | Åpne data | NLOD 1.0 | 2026-12-01 |

All four UUIDs resolve, titles match `config/datasets.yaml`, `AccessIsOpendata=true`,
`AccessIsRestricted=false`. All are vector (`SpatialRepresentation: Vektor`).

## Distributions listed in metadata vs. original config

| Dataset | Original config | Listed in metadata | Decision |
|---|---|---|---|
| Brannstasjoner | `geonorge_download` | Geonorge Download API (FGDB, GML, SOSI, PostGIS; county/municipality/national); Atom feeds per format | keep; **not implemented** |
| Turrutebasen | `wfs` `wfs.geonorge.no/skwms1/wfs.turogfriluftsruter` | Download API (FGDB, GML, GPX, SOSI, PostGIS); Atom feeds; WMS. **No WFS listed.** | WFS exists (GetCapabilities OK, WFS 2.0.0/1.1.0, `ImplementsResultPaging`), but is not linked from the dataset record; keep as candidate, **not implemented** |
| Naturvernområder | `atom` `.../atom/atom_tjenestefeed.xml` | Download API (Miljødirektoratet), own download page, ArcGIS REST, Atom `.../atom/datasett/vern.xml` | the configured URL is a **service-level** feed covering many datasets; switched to the dataset-level feed from metadata; **not implemented** |
| Grunnvannsborehull | `ogc_api_features` `geo.ngu.no/api/features/grunnvannborehull` | exactly this (`OGC:API-Features`), plus Download API, Atom | **implemented** |

## Grunnvannsborehull OGC API Features contract (verified)

* Landing page `/api/features/grunnvannborehull`: conformance includes OGC API Features
  Part 1 core + GeoJSON, Part 2 CRS; `itemCount` 155 775; licence link **NLOD 2.0**
  (catalogue says NLOD 1.0 — discrepancy recorded, config says "NLOD").
* 8 collections, all Point, storage CRS EPSG:25833: `bronnpark`, `energibronn`,
  `grunnvannbronn`, `grunnvannoppkomme`, `lgnbronn`, `lgngrunnvannoppkomme`,
  `lgnomraderefpkt`, `sonderboring`. All are on the allowlist.
* `/items`: GeoJSON, `Content-Crs: <http://www.opengis.net/def/crs/OGC/1.3/CRS84>`
  (lon/lat), `numberMatched`/`numberReturned`, `rel=next` offset links that keep the
  `bbox`, `limit` default 10 / max 10 000, `bbox` in CRS84 with intersects semantics.
* Feature `id`s are unique per collection only → prefixed `collection/id`.
* Collection extents reach lon −22…86 / lat 10…71, i.e. some source points lie far
  outside Norway (likely coordinate errors). A national extraction would fail the
  supported-region check; the bounded pilot extraction is not affected.
* Server bbox filtering measured against a padded request (pad 0.05°) for all 8
  collections in the pilot bbox: 0 points missed inside the bbox, 0 returned outside.
* Source update time: the collection temporal extent is a single instant
  (2026-11-19T23:00Z) and the response carries `timeStamp`; their meaning as a data
  revision is undocumented, so they are stored as raw provenance and
  `source_updated_at` is left unknown.

## Pilot scope

All four datasets declare the scope bbox `[10.2, 63.35, 10.6, 63.48]` (lon/lat,
Trondheim). Only features retrieved for this bbox are indexed; queries outside it get
`unknown` for the dataset, never `no_cell_match`.
