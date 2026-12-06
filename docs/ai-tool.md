# Using the search API as an AI tool

The HTTP API is the tool; the LLM only translates the user's intent into a call and
explains the result. It must not invent geometry, dataset IDs or feature counts, and it must
keep the uncertainty categories (`candidates`, `no_cell_match`, `unknown`) intact.
No LLM or API key is needed for development or tests.

## Tool definition (JSON Schema, function-calling style)

The authoritative contract is `GET /openapi.json` (operation `search_datasets_by_polygon`).

```json
{
  "name": "search_datasets_by_polygon",
  "description": "Find candidate Geonorge datasets (from a small curated registry) whose indexed features occupy H3 cells shared with a polygon. Candidates are approximate: exact feature intersection is not verified. 'no_cell_match' is not proof of absence; 'unknown' means the dataset could not be evaluated. matching_cell_count is not a feature count.",
  "parameters": {
    "type": "object",
    "required": ["geometry"],
    "properties": {
      "geometry": {
        "type": "object",
        "description": "GeoJSON Polygon or MultiPolygon in WGS84; positions are [longitude, latitude]. Must be supplied by the user or a trusted geocoder, never invented.",
        "required": ["type", "coordinates"],
        "properties": {
          "type": {"enum": ["Polygon", "MultiPolygon"]},
          "coordinates": {"type": "array"}
        }
      },
      "include_matching_cells": {"type": "boolean", "default": false}
    }
  }
}
```

## Example invocation (user-supplied polygon)

User: *"Which datasets have something inside this area?"* with a drawn polygon.

```bash
curl -s -X POST http://127.0.0.1:8000/search -H 'content-type: application/json' -d '{
  "geometry": {"type": "Polygon",
               "coordinates": [[[10.38,63.41],[10.46,63.41],[10.46,63.45],[10.38,63.45],[10.38,63.41]]]}
}'
```

Abridged response with the synthetic demo index:

```json
{
  "index": {"index_scheme": "h3", "resolution": 8, "method_version": "h3-v4-planar-lonlat-dwithin-v1"},
  "query": {"cell_count": 54, "area_km2_geodesic": 17.808569},
  "candidates": [
    {"title": "SYNTHETIC points (EPSG:25833)", "matching_cell_count": 16, "scope_relation": "within"},
    {"title": "SYNTHETIC lines", "matching_cell_count": 16, "scope_relation": "within"}
  ],
  "no_cell_match": [{"title": "SYNTHETIC polygons"}, {"title": "SYNTHETIC empty dataset"}, {"title": "SYNTHETIC lat/lon axis-order points (EPSG:4326 authority order)"}],
  "unknown": [{"title": "SYNTHETIC unavailable dataset (source missing on purpose)", "reason": "not indexed: latest attempt failed (...)"}]
}
```

A faithful explanation: *"Two datasets in the prototype registry have indexed features in
H3 cells overlapping your area (exact overlap not verified). Three have no indexed features
in those cells. One could not be checked because its index is missing. Only the prototype's
curated registry was searched, not all of Geonorge."*
