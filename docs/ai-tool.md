# Using the search API as an AI tool

The HTTP API is the tool. An LLM may translate a user's request into a call and explain the
result; it must not compute cells, invent geometry, dataset ids or feature counts, and it
must keep the three outcome categories apart. No LLM or API key is needed to run or test
the prototype. The authoritative contract is `GET /openapi.json`.

## Rules for the calling agent

* The polygon must come from the user (drawn, pasted) or a trusted geocoder, in WGS84
  `[longitude, latitude]` order. If the API rejects it (HTTP 422), report the reason; do
  not "fix" it by swapping axes or simplifying it without telling the user.
* `candidates`: the dataset has indexed features in at least one H3 cell shared with the
  polygon. Say "may have data in the area"; exact overlap is not verified.
* `no_cell_match`: no shared cell inside the dataset's indexed scope. Say "no indexed
  data found", never "there is nothing there".
* `unknown`: the dataset could not be evaluated for this area (not indexed, failed, or the
  area is outside its indexed scope). Report it with the reason.
* `matching_cell_count` is not a feature count; `matching_cell_fraction` is a share of
  query cells, not of area. Only the prototype's small curated registry is searched.

## Tool definitions (function-calling style)

```json
[
  {
    "name": "search_datasets_by_polygon",
    "description": "Find datasets in the prototype's curated Geonorge registry that may have features in a polygon. Returns candidates (shared H3 index cells; exact overlap NOT verified), no_cell_match (no indexed data found inside the indexed scope; not proof of absence) and unknown (could not be evaluated, with reason). matching_cell_count is not a feature count.",
    "parameters": {
      "type": "object",
      "required": ["geometry"],
      "properties": {
        "geometry": {
          "type": "object",
          "description": "GeoJSON Polygon or MultiPolygon, WGS84, positions [longitude, latitude]. Supplied by the user or a trusted geocoder; never invented.",
          "required": ["type", "coordinates"],
          "properties": {"type": {"enum": ["Polygon", "MultiPolygon"]}, "coordinates": {"type": "array"}}
        }
      }
    }
  },
  {
    "name": "list_datasets",
    "description": "List the registry: every dataset with licence, eligibility, indexed scope, latest index attempt and active snapshot freshness. Use it to explain what was and was not searched.",
    "parameters": {"type": "object", "properties": {}}
  },
  {
    "name": "cell_info",
    "description": "Per-dataset status (occupied / not_occupied / unknown) of one H3 cell id, e.g. a cell the user clicked on the map.",
    "parameters": {"type": "object", "required": ["cell_id"], "properties": {"cell_id": {"type": "string"}}}
  }
]
```

They map to `POST /search`, `GET /datasets` and `GET /cells/{cell_id}`
(operation ids `search_datasets_by_polygon`, `list_datasets`, `cell_info`).

## Example 1: user-supplied polygon in Trondheim (Midtbyen)

User: *"Which datasets have something in this area?"* and draws a ~1.5 km² rectangle over
Midtbyen (the `local_midtbyen` polygon in [results.md](results.md)).

```bash
curl -s -X POST http://127.0.0.1:8000/search -H 'content-type: application/json' -d '{
  "geometry": {"type": "Polygon", "coordinates": [[[10.385,63.425],[10.41,63.425],[10.41,63.436],[10.385,63.436],[10.385,63.425]]]}
}'
```

Response from the real index (`config/datasets.yaml`, indexed 2026-12-06 ~01:25–01:30 UTC),
abridged (snapshot details and notes omitted):

```json
{
  "index": {"index_scheme": "h3", "resolution": 8, "method_version": "h3-v4-planar-lonlat-dwithin-v1"},
  "query": {"cell_count": 7, "area_km2_geodesic": 1.530398},
  "search_universe": {"registry_dataset_count": 4, "evaluated_dataset_count": 4, "unknown_dataset_count": 0},
  "candidates": [
    {"uuid": "d1422d17-6d95-4ef1-96ab-8af31744dd63", "title": "Turrutebasen",
     "metadata_url": "https://kartkatalog.geonorge.no/metadata/d1422d17-6d95-4ef1-96ab-8af31744dd63",
     "matching_cell_count": 7, "matching_cell_fraction": 1.0, "scope_relation": "within", "warnings": []},
    {"uuid": "82cd33ef-52dd-4c83-b2d6-e55a0941b33b", "title": "Grunnvannsborehull",
     "metadata_url": "https://kartkatalog.geonorge.no/metadata/82cd33ef-52dd-4c83-b2d6-e55a0941b33b",
     "matching_cell_count": 4, "matching_cell_fraction": 0.571429, "scope_relation": "within", "warnings": []}
  ],
  "no_cell_match": [
    {"uuid": "0ccce81d-a72e-46ca-8bd9-57b362376485", "title": "Brannstasjoner", "scope_relation": "within"},
    {"uuid": "5857ec0a-8d2c-4cd8-baa2-0dc54ae213b4", "title": "Naturvernområder", "scope_relation": "within"}
  ],
  "unknown": []
}
```

A faithful explanation:

> Two datasets in the prototype's registry may have data in your area: **Turrutebasen**
> (hiking/outdoor routes; indexed features in all 7 index cells covering the area) and
> **Grunnvannsborehull** (groundwater wells; 4 of 7 cells). The cell match does not prove that a
> feature lies exactly inside your polygon. **Brannstasjoner** and **Naturvernområder** have no
> indexed data in these cells, which does not prove there is nothing there. Only these four
> datasets were searched, not all of Geonorge.

(In the reference evaluation, both candidates here are true positives: 62 route features and
7 wells intersect this polygon.)

## Example 2: outside the pilot scope (Bergen)

For the polygon `[[5.30,60.38],[5.34,60.38],[5.34,60.40],[5.30,60.40],[5.30,60.38]]` the
national datasets **Turrutebasen** and **Brannstasjoner** are candidates, while
**Grunnvannsborehull** and **Naturvernområder** are `unknown` with reason *"no cell match inside
indexed scope, but query is 'outside' relative to it"*. The agent must say that these two
were not indexed for Bergen, not that they have no data there.

## Example 3: wrong axis order

Sending `[latitude, longitude]` positions returns HTTP 422 with
`geometry bounds (63.425, 10.385, 63.436, 10.41) outside supported region [-10.0, 55.0, 35.0, 82.0] (lon/lat); check CRS and axis order`.
The agent should report this and ask for (or re-derive from the user's input) the polygon
in `[longitude, latitude]` order, rather than silently swapping.

## Example 4: a clicked cell

`GET /cells/8808158dc7fffff` (the res-8 cell at 63.4305 N, 10.3975 E) gives
`occupied_count: 2`: Grunnvannsborehull and Turrutebasen `occupied`, Brannstasjoner and
Naturvernområder `not_occupied`. Coarser cell ids (down to res 4) return the same structure
with `"aggregated": true`, meaning "some index cell inside this overview cell is occupied".
