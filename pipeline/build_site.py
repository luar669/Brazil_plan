"""Assemble the static website in output/site/ from web/ and the pipeline outputs.

Usage: python -m pipeline.build_site [config/pilot.yaml]   (run after build_grid, build_detail, market and listings match)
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
]


def round_coords(obj, nd=6):
    if isinstance(obj, list):
        return [round_coords(o, nd) for o in obj]
    if isinstance(obj, float):
        return round(obj, nd)
    return obj


def slim(path, keep=None):
    fc = json.loads(Path(path).read_text())
    for f in fc["features"]:
        if keep:
            f["properties"] = {k: v for k, v in f["properties"].items() if k in keep or k.startswith("s_")}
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
        "weights": cfg["weights"],
        "labels": LABELS,
        "sources": "IBGE BC25 and Census 2022, Copernicus DEM, Overture Maps (OSM, Google, Microsoft)",
        "built": datetime.date.today().isoformat(),
    })
    write_js("grid", slim(OUT / "grid.geojson", KEEP_GRID))
    write_js("coast", slim(OUT / "coast.geojson"))
    write_js("buildings", slim(OUT / "buildings.geojson"))
    write_js("openland", slim(OUT / "openland.geojson"))
    write_js("services", slim(OUT / "services.geojson"))
    write_js("agencies", slim(OUT / "agencies.geojson"))
    write_js("hoods", json.loads((Path("market") / "neighbourhoods.json").read_text()))
    lst = OUT / "listings.geojson"
    write_js("listings", slim(lst) if lst.exists() else {"type": "FeatureCollection", "features": []})
    size = sum(f.stat().st_size for f in SITE.rglob("*") if f.is_file())
    print(f"wrote {SITE}/ ({size // 1024} KB)")


if __name__ == "__main__":
    main(*sys.argv[1:])
