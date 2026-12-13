"""A simple street map drawn from our own open data, for when map tiles cannot load.

Usage: python -m pipeline.basemap [config/pilot.yaml]   (run after fetch; part of `pipeline.run setup`)
Output: output/basemap.json with land (the town and its neighbours, IBGE BC25) and roads (Overture/OSM, with
class, name and paving). The site uses it as the "Our map" base layer, and switches to it by itself when
OpenStreetMap or satellite tiles fail to load (no internet, or a page that blocks outside images).
"""
import json
import sys

import yaml

from pipeline.build_grid import METRIC, OUT, RAW, WGS, load_town, read_parquet_geo

DROP = ["footway", "path", "steps", "cycleway", "pedestrian", "bridleway", "track"]
RANK = {"motorway": 1, "trunk": 1, "primary": 2, "secondary": 2, "tertiary": 3, "residential": 4,
        "living_street": 4, "unclassified": 4, "service": 5}


def main(cfg_path="config/pilot.yaml"):
    cfg = yaml.safe_load(open(cfg_path))
    town, others = load_town(cfg["town"]["ibge_code"])
    land = []
    for name, g in [("town", town), ("neighbour", others)]:
        for geom in g.to_crs(METRIC).geometry.simplify(15).to_crs(WGS):
            land.append({"type": "Feature", "properties": {"kind": name}, "geometry": geom.__geo_interface__})

    rd = read_parquet_geo(RAW / "roads.parquet")
    rd = rd[(rd["subtype"] == "road") & ~rd["class"].isin(DROP)].copy()
    rd["rank"] = rd["class"].map(RANK).fillna(4).astype(int)
    rd["paved"] = rd["road_surface"].apply(lambda v: v[0]["value"] if v is not None and len(v) else None)
    rd["name"] = rd["names"].apply(lambda n: (n or {}).get("primary") if n is not None else None)
    rd["geometry"] = rd.to_crs(METRIC).geometry.simplify(3).to_crs(WGS)
    roads = []
    for _, r in rd.iterrows():
        gi = r.geometry.__geo_interface__
        gi["coordinates"] = _round(gi["coordinates"])
        roads.append({"type": "Feature", "geometry": gi,
                      "properties": {"r": int(r["rank"]), "p": 1 if r["paved"] == "paved" else 0,
                                     **({"n": r["name"]} if r["name"] else {})}})
    for f in land:
        f["geometry"] = json.loads(json.dumps(f["geometry"]))
        f["geometry"]["coordinates"] = _round(f["geometry"]["coordinates"])
    out = {"land": {"type": "FeatureCollection", "features": land},
           "roads": {"type": "FeatureCollection", "features": roads}}
    OUT.mkdir(exist_ok=True)
    (OUT / "basemap.json").write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False))
    print(f"basemap: {len(land)} land polygons, {len(roads)} roads")


def _round(c, nd=5):
    if isinstance(c, (list, tuple)):
        return [_round(x, nd) for x in c]
    return round(c, nd)


if __name__ == "__main__":
    main(*sys.argv[1:])
