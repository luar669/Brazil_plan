"""Assemble the static website in output/site/ from web/ and the pipeline outputs.

Usage: python -m pipeline.build_site [config/pilot.yaml]   (run after build_grid, build_detail, market, listings match
and valuation; or simply `python -m pipeline.run analysis`)
Open output/site/index.html in a browser (works from disk, no server needed),
or publish output/site/ on any static host such as GitHub Pages.
"""
import datetime
import json
import shutil
import sys
from pathlib import Path

import yaml

from pipeline.make_map import LABELS

OUT = Path("output")
SITE = OUT / "site"
WEB = Path("web")

KEEP_GRID = [
    "h3", "passes", "score", "dist_sea_m", "elevation_m", "built_share", "buildings", "addresses_500m",
    "large_buildings_500m", "water_share", "sewer_share", "dist_road_m", "dist_paved_road_m",
    "dist_main_road_m", "dist_hospital_km", "dist_supermarket_km", "shops_2km", "restaurants_2km",
    # from pipeline.valuation (output/potential.csv)
    "land_use", "potential_future", "potential_reason", "development_history", "hh_2010", "hh_2022", "hh_growth",
]


def clean(v):
    """JSON has no NaN: write None instead."""
    if isinstance(v, float) and v != v:
        return None
    return v


def round_coords(obj, nd=5):  # 5 decimals = about 1 m
    if isinstance(obj, list):
        return [round_coords(o, nd) for o in obj]
    if isinstance(obj, float):
        return round(obj, nd)
    return obj


def slim(path, keep=None, extra=None, key="h3"):
    fc = json.loads(Path(path).read_text())
    for f in fc["features"]:
        if extra is not None:
            f["properties"].update(extra.get(f["properties"].get(key), {}))
        if keep:
            f["properties"] = {k: v for k, v in f["properties"].items() if k in keep or k.startswith("s_")}
        f["properties"] = {k: clean(v) for k, v in f["properties"].items()}
        f["geometry"]["coordinates"] = round_coords(f["geometry"]["coordinates"])
    return fc


def write_js(name, obj):
    (SITE / "data" / f"{name}.js").write_text(
        f"window.DATA = window.DATA || {{}}; window.DATA[{json.dumps(name)}] = " + json.dumps(obj, separators=(",", ":")) + ";\n"
    )


def main(cfg_path="config/pilot.yaml"):
    cfg = yaml.safe_load(open(cfg_path))
    if SITE.exists():
        shutil.rmtree(SITE)
    shutil.copytree(WEB, SITE)
    (SITE / "data").mkdir()
    write_js("config", {
        "town": cfg["town"]["name"],
        "max_distance_to_sea_m": cfg["hard_filters"]["max_distance_to_sea_m"],
        "filters": cfg["hard_filters"],
        "filter_limits": {"max_distance_to_sea_m": cfg["grid"].get("analysis_distance_m", cfg["hard_filters"]["max_distance_to_sea_m"]),
                          "max_elevation_m": cfg["grid"].get("analysis_max_elevation_m", cfg["hard_filters"]["max_elevation_m"])},
        "weights": cfg["weights"],
        "labels": LABELS,
        "sources": "IBGE BC25 and Census 2022, Copernicus DEM, Overture Maps (OSM, Google, Microsoft)",
        "built": datetime.date.today().isoformat(),
    })
    pot = OUT / "potential.csv"
    extra = None
    if pot.exists():
        import pandas as pd
        p = pd.read_csv(pot).set_index("h3")
        p = p.astype(object).where(p.notna(), None)
        extra = p.to_dict("index")
    write_js("grid", slim(OUT / "grid.geojson", KEEP_GRID, extra))
    write_js("coast", slim(OUT / "coast.geojson"))
    write_js("buildings", slim(OUT / "buildings.geojson"))
    # open land is the biggest layer: store it as compact rows [lat, lng, elevation, weight, hexagon number]
    ol = json.loads((OUT / "openland.geojson").read_text())
    hexes = sorted({f["properties"]["h3"] for f in ol["features"]})
    hi = {h: i for i, h in enumerate(hexes)}
    rows = [[round(f["geometry"]["coordinates"][1], 5), round(f["geometry"]["coordinates"][0], 5),
             round(f["properties"]["elevation_m"] or 0), clean(f["properties"]["weight"]), hi[f["properties"]["h3"]]]
            for f in ol["features"]]
    write_js("openland", {"hex": hexes, "pts": rows})
    write_js("services", slim(OUT / "services.geojson"))
    write_js("agencies", slim(OUT / "agencies.geojson"))
    write_js("hoods", json.loads((Path("market") / "neighbourhoods.json").read_text()))
    bm = OUT / "basemap.json"
    write_js("basemap", json.loads(bm.read_text()) if bm.exists() else None)
    val = OUT / "valuation.json"
    write_js("valuation", json.loads(val.read_text()) if val.exists() else None)
    vl = OUT / "valuation_listings.csv"
    rows = []
    if vl.exists():
        import pandas as pd
        t = pd.read_csv(vl)
        t = t.astype(object).where(t.notna(), None)
        rows = [{k: clean(v) for k, v in r.items()} for r in t.to_dict("records")]
    write_js("valuation_listings", rows)
    lst = OUT / "listings.geojson"
    write_js("listings", slim(lst) if lst.exists() else {"type": "FeatureCollection", "features": []})
    size = sum(f.stat().st_size for f in SITE.rglob("*") if f.is_file())
    print(f"wrote {SITE}/ ({size // 1024} KB)")


if __name__ == "__main__":
    main(*sys.argv[1:])
