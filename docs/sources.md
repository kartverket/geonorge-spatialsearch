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
| Brannstasjoner | `geonorge_download` | Geonorge Download API (FGDB, GML, SOSI, PostGIS; county/municipality/national); Atom feeds per format | **implemented**: national GML file, scope `full` |
| Turrutebasen | `wfs` `wfs.geonorge.no/skwms1/wfs.turogfriluftsruter` | Download API (FGDB, GML, GPX, SOSI, PostGIS); Atom feeds; WMS. **No WFS listed.** | WFS adapter implemented and evaluated, then **replaced by the Download API national GML file** (decision 2026-12-06, after the WFS instability below) |
| Naturvernområder | `atom` `.../atom/atom_tjenestefeed.xml` | Download API (Miljødirektoratet), own download page, ArcGIS REST, Atom `.../atom/datasett/vern.xml` | the configured URL is a **service-level** feed covering many datasets; switched to the dataset-level feed from metadata; **implemented**: Trøndelag GPKG, filtered to the pilot bbox |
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

## Turrutebasen WFS contract (verified 2026-12-06)

* WFS 2.0.0 / 1.1.0 (deegree). Feature types (namespace
  `http://skjema.geonorge.no/SOSI/produktspesifikasjon/TurOgFriluftsruter/20171210`):
  `app:Fotrute`, `app:Skiløype`, `app:Sykkelrute`, `app:AnnenRute` (LineString),
  `app:RuteInfoPunkt` (Point). All five are on the allowlist.
* Output formats: GML 3.2 only (no GeoJSON). Read with the GDAL GML driver via pyogrio,
  `DOWNLOAD_SCHEMA=NO` (no DescribeFeatureType request; only geometry and `gml_id` are used).
* `ImplementsResultPaging = FALSE`. GetFeature responses have `numberMatched="unknown"` and
  `numberReturned="0"` even when members are returned (deegree quirk, stated in the response).
  `resultType=hits` returns a real `numberMatched`.
* Default CRS `urn:ogc:def:crs:EPSG::4258` (lat/lon authority order). We request
  `srsName=urn:ogc:def:crs:EPSG::25833` (east/north) and send the bbox in EPSG::4258 as
  `lat_min,lon_min,lat_max,lon_max`.
* Server bbox filtering, exact pilot bbox vs 0.05°-padded request, intersection computed
  locally in lon/lat: 674 features should intersect, 0 missing, 0 returned without
  intersecting (lines crossing the edge included).
* **Instability observed** 2026-12-06 01:55–02:20 CET: for the same bbox, `app:Fotrute`
  went 152 → 156 → 166 → 169 → 477 → 478, `app:Sykkelrute` was 0 in one run (both hits and
  GetFeature) and 46 otherwise; one GetFeature timed out after 120 s. Fotrute ids only
  increased (none removed) and new features carried old `oppdateringsdato` (latest
  2025-02-26), consistent with a bulk reload in progress (not confirmed with the provider).
  During such a reload, hits and GetFeature agree, so count checks alone cannot detect it.

## Brannstasjoner — Geonorge Download API (verified 2026-12-06)

* Capabilities `https://nedlasting.geonorge.no/api/capabilities/<uuid>`; endpoints are taken from
  `_links` by `rel` (`http://rel.geonorge.no/download/area`, `.../order`), as the official
  documentation (https://nedlasting.geonorge.no/help/documentation) prescribes.
* Areas: `landsdekkende` 0000, 11 `fylke`, 351 `kommune`; projections 25832/25833/25835/3035/4258;
  formats FGDB, GML, SOSI, PostGIS. National file offered in 25833 (FGDB/SOSI/GML/PostGIS).
* `POST /api/order` without e-mail returns `files[]` with `status: ReadyForDownload` immediately
  for this open dataset; the download URL 302-redirects to a zip (43.5 KB) with one GML 3.2
  file (`gml:FeatureCollection` / `gml:featureMember`, `urn:ogc:def:crs:EPSG::25833`), 638
  `app:Brannstasjon` points.
* The documentation states that a non-matching area/projection/format returns an empty
  `files` list; the adapter treats that as an error.
* `Last-Modified` of the national file changed from 2026-12-05 01:19:01 to 2026-12-06 01:18:43
  UTC between two orders an hour apart (different ETag and size): the file appears to be
  regenerated nightly. `source_updated_at` therefore means "file generated", not "data edited".

## Naturvernområder — Atom feed (verified 2026-12-06)

* Dataset feed `.../atom/datasett/vern.xml` (`up` link: the service feed; `describedby`: the
  Kartkatalog record). 2 536 entries, one per format × area × CRS, each with Atom categories
  (CRS URI, format, area code) and one `alternate` link with `length`.
* Selected entry: categories `50` (Trøndelag), `GPKG`, `.../EPSG:25833`; zip 4 792 847 bytes
  (equals the advertised `length`), one 16 MB GeoPackage. Entry `updated` values have no
  time zone (feed `updated` 06:00:59 vs HTTP `Last-Modified` 05:01:10 GMT suggests local
  time); kept raw. The national GPKG is ~52 MB.
* GeoPackage layers: `Naturvernområde` (417 MultiPolygon, the protected areas),
  `Naturverngrense` (2 821 boundary lines), `Teiggrensepunkt` (2 058 boundary points), all
  EPSG:25833, "Measured 3D" (Z+M). Only `Naturvernområde` is allowlisted: the other layers
  describe the boundaries of the same areas. Z and M are dropped.
* The pilot bbox lies entirely inside Trøndelag (nearest other county is far west of
  lon 10.2), so the county file covers the declared scope. 4 of 417 areas intersect it.

## Turrutebasen — Download API national file (in use)

* National GML/EPSG:25833 zip 74 255 795 bytes (`Last-Modified` 2026-12-03 05:08 GMT, matching the
  catalogue `DateUpdated` 2026-12-03); one GML file of 497 928 301 bytes.
  (Trøndelag file: 9 091 443 bytes, 2026-12-02 — not used.)
* Layers: Fotrute 138 724, Sykkelrute 11 959, Skiløype 12 868, AnnenRute 2 429 (LineString),
  RuteInfoPunkt 9 811 (Point); total 175 791 = number of `gml:featureMember` elements.
  All five layers are read; the drop guard works per layer.
* In the pilot bbox the reference evaluation gives exactly the same TP/FP/FN/TN as the
  final WFS extraction (675 features), i.e. the two distributions agree there.

## Pilot scope

Grunnvannsborehull and Naturvernområder declare the scope bbox
`[10.2, 63.35, 10.6, 63.48]` (lon/lat, Trondheim). Only features intersecting it are indexed;
queries outside it get `unknown` for the dataset, never `no_cell_match`. Brannstasjoner and
Turrutebasen are indexed from complete national files and declare scope `full`.
