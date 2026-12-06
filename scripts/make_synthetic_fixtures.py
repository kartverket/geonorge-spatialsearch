"""Generate deterministic synthetic GeoJSON fixtures for the demo registry.

All data is fabricated for testing; it does not represent real features.
Run: uv run python scripts/make_synthetic_fixtures.py
"""

import json
from pathlib import Path

from pyproj import Transformer

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "synthetic"
LON0, LAT0 = 10.40, 63.42  # around Trondheim


def fc(features, crs_name=None):
    doc = {"type": "FeatureCollection", "features": features}
    if crs_name:
        doc["crs"] = {"type": "name", "properties": {"name": crs_name}}
    return doc


def feature(fid, geometry):
    return {"type": "Feature", "id": fid, "properties": {"synthetic": True}, "geometry": geometry}


def write(name, doc):
    (OUT / name).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    # Points stored in EPSG:25833 (UTM 33N, easting/northing) to exercise reprojection.
    to_utm = Transformer.from_crs("OGC:CRS84", "EPSG:25833", always_xy=True)
    pts = []
    for i in range(5):
        for j in range(4):
            e, n = to_utm.transform(LON0 + 0.02 * i, LAT0 + 0.01 * j)
            pts.append(feature(f"p{i}{j}", {"type": "Point", "coordinates": [round(e, 2), round(n, 2)]}))
    pts.append(feature("multi", {"type": "MultiPoint", "coordinates": [list(map(lambda v: round(v, 2), to_utm.transform(LON0 + 0.3, LAT0 + 0.1)))]}))
    pts.append(feature("nogeom", None))
    write("points_utm33.geojson", fc(pts, "EPSG:25833"))

    # Points in EPSG:4326 authority axis order (lat, lon), as e.g. WFS 2.0 returns.
    write(
        "points_epsg4326_latlon.geojson",
        fc([feature("a", {"type": "Point", "coordinates": [LAT0 + 0.05, LON0 + 0.05]})]),
    )

    lines = [
        feature("long", {"type": "LineString", "coordinates": [[LON0 - 0.05, LAT0 - 0.02], [LON0 + 0.15, LAT0 + 0.06]]}),
        feature("multi", {"type": "MultiLineString", "coordinates": [
            [[LON0 + 0.2, LAT0], [LON0 + 0.21, LAT0 + 0.001], [LON0 + 0.25, LAT0 + 0.03]],
            [[LON0 + 0.3, LAT0 - 0.01], [LON0 + 0.3005, LAT0 - 0.0101]],
        ]}),
    ]
    write("lines.geojson", fc(lines))

    outer = [[LON0, LAT0 + 0.08], [LON0 + 0.12, LAT0 + 0.08], [LON0 + 0.12, LAT0 + 0.14], [LON0, LAT0 + 0.14], [LON0, LAT0 + 0.08]]
    hole = [[LON0 + 0.03, LAT0 + 0.095], [LON0 + 0.03, LAT0 + 0.125], [LON0 + 0.09, LAT0 + 0.125], [LON0 + 0.09, LAT0 + 0.095], [LON0 + 0.03, LAT0 + 0.095]]
    polys = [
        feature("with_hole", {"type": "Polygon", "coordinates": [outer, hole]}),
        feature("multi", {"type": "MultiPolygon", "coordinates": [
            [[[LON0 - 0.1, LAT0], [LON0 - 0.08, LAT0], [LON0 - 0.08, LAT0 + 0.01], [LON0 - 0.1, LAT0 + 0.01], [LON0 - 0.1, LAT0]]],
            [[[LON0 - 0.1, LAT0 + 0.05], [LON0 - 0.0998, LAT0 + 0.05], [LON0 - 0.0998, LAT0 + 0.0501], [LON0 - 0.1, LAT0 + 0.05]]],
        ]}),
    ]
    write("polygons.geojson", fc(polys))
    write("empty.geojson", fc([]))


if __name__ == "__main__":
    main()
