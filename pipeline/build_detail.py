"""Lot-level layers for the zone detail view.

Usage: python -m pipeline.build_detail [config/pilot.yaml]   (run after build_grid)
Outputs in output/:
- buildings.geojson   footprints in the coastal strip, with area, floors, open land around, candidate flag
- openland.geojson    points on open, elevated land inside passing hexagons (the heatmap)
- services.geojson    named hospitals, food shops and restaurants near the strip
"""
import sys
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import rasterio
import yaml
from shapely.geometry import Point

from pipeline.build_grid import METRIC, WGS, RAW, OUT, read_parquet_geo

OPEN_RES = 12  # about 300 m2 per cell, roughly a small lot


def elevation_at(points_wgs):
    elev = np.full(len(points_wgs), np.nan)
    for f in sorted(RAW.glob("Copernicus_DSM_*.tif")):
        with rasterio.open(f) as src:
            b = src.bounds
            xs, ys = points_wgs.x.values, points_wgs.y.values
            inside = (xs >= b.left) & (xs <= b.right) & (ys >= b.bottom) & (ys <= b.top)
            if inside.any():
                vals = np.array([v[0] for v in src.sample(zip(xs[inside], ys[inside]))], dtype=float)
                elev[inside] = vals
    return elev


def main(cfg_path="config/pilot.yaml"):
    cfg = yaml.safe_load(open(cfg_path))
    hf = cfg["hard_filters"]
    grid = gpd.read_file(OUT / "grid.geojson").to_crs(METRIC)
    strip = grid.union_all()

    print("buildings")
    bld = read_parquet_geo(RAW / "buildings.parquet").to_crs(METRIC)
    bld = bld[bld.intersects(strip)].copy()
    bld["area_m2"] = bld.area.round(0)
    bld["floors"] = bld["num_floors"]
    est = bld["floors"].isna() & bld["height"].notna()
    bld.loc[est, "floors"] = (bld.loc[est, "height"] / 3).round()
    bld["source"] = bld["sources"].apply(lambda s: s[0]["dataset"] if s is not None and len(s) else None)
    # open land around each building: share of a 30 m ring not covered by other footprints
    ring = bld.buffer(30)
    sidx = bld.sindex
    open_share = []
    for i, r in enumerate(ring):
        cand = bld.iloc[sidx.query(r, predicate="intersects")]
        covered = cand.geometry.intersection(r).union_all().area if len(cand) else 0
        open_share.append(1 - covered / r.area)
    bld["open_around"] = np.round(open_share, 2)
    j = gpd.sjoin(gpd.GeoDataFrame(geometry=bld.centroid, crs=METRIC), grid[["h3", "score", "geometry"]], predicate="within")
    j = j[~j.index.duplicated()]
    bld["h3"] = j["h3"].reindex(bld.index)
    bld["zone_score"] = j["score"].reindex(bld.index)
    # a house is a candidate when it is small, low, has at least 80% of a 30 m ring around it open, and sits in a passing hexagon
    bld["candidate"] = (
        (bld["area_m2"].between(40, 400))
        & (bld["floors"].fillna(1) <= 2)
        & (bld["open_around"] >= 0.8)
    )  # the site shows a candidate only while its hexagon passes the current filters
    keep = ["h3", "area_m2", "floors", "open_around", "source", "candidate", "zone_score", "geometry"]
    bld[keep].to_crs(WGS).to_file(OUT / "buildings.geojson", driver="GeoJSON")
    print(f"  {len(bld)} buildings, {int(bld['candidate'].sum())} candidate houses")

    print("open land")
    passing = grid  # every hexagon: the site filters open land by the current distance and elevation
    cells = set()
    for c in passing["h3"]:
        cells |= set(h3.cell_to_children(c, OPEN_RES))
    pts = gpd.GeoDataFrame(
        {"cell": list(cells)},
        geometry=[Point(h3.cell_to_latlng(c)[::-1]) for c in cells],
        crs=WGS,
    )
    pm = pts.to_crs(METRIC)
    near_bld = gpd.sjoin_nearest(pm[["geometry"]], bld[["geometry"]], distance_col="d", max_distance=200)
    d = near_bld.groupby(level=0)["d"].min().reindex(pm.index).fillna(200)
    pts["dist_building_m"] = d.round(0).values
    pts["elevation_m"] = np.round(elevation_at(pts.geometry), 1)
    pts["parent"] = [h3.cell_to_parent(c, cfg["grid"]["h3_resolution"]) for c in pts["cell"]]
    pts = pts.merge(passing[["h3", "score"]], left_on="parent", right_on="h3", how="left")
    # open land: no footprint within 15 m, inside the elevation band; a building within 150 m suggests road and power access
    top = cfg["grid"].get("analysis_max_elevation_m", hf["max_elevation_m"])
    ok = (pts["dist_building_m"] >= 15) & pts["elevation_m"].between(2, top)
    pts = pts[ok].copy()
    pts["access"] = np.where(pts["dist_building_m"] <= 150, 1, 0)
    pts["weight"] = (pts["score"] / 100 * (0.5 + 0.5 * pts["access"])).round(2)
    pts[["parent", "elevation_m", "dist_building_m", "access", "weight", "geometry"]].rename(columns={"parent": "h3"}).to_file(
        OUT / "openland.geojson", driver="GeoJSON"
    )
    print(f"  {len(pts)} open-land points")

    print("services")
    pl = read_parquet_geo(RAW / "places.parquet").to_crs(METRIC)
    cat = pl["basic_category"].fillna("")
    name = pl["names"].apply(lambda n: (n or {}).get("primary") or "")
    conf = pl["confidence"].fillna(0)
    kinds = pd.Series(None, index=pl.index, dtype=object)
    kinds[(cat == "hospital") & name.str.contains("hospital", case=False) & (conf >= 0.6)] = "hospital"
    kinds[cat.str.contains("food_and_beverage_store|grocery|supermarket|convenience") & (conf >= 0.5)] = "food shop"
    kinds[cat.str.contains("restaurant|casual_eatery|cafe|bar|bakery") & (conf >= 0.5)] = "restaurant"
    kinds[(cat.str.contains("pharmacy")) & (conf >= 0.5)] = "pharmacy"
    sv = pl[kinds.notna()].assign(kind=kinds[kinds.notna()], name=name[kinds.notna()])
    sv = sv[sv.distance(strip) <= 20000]
    sv[["name", "kind", "geometry"]].to_crs(WGS).to_file(OUT / "services.geojson", driver="GeoJSON")
    print(f"  {len(sv)} services")


if __name__ == "__main__":
    main(*sys.argv[1:])
