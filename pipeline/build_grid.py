"""Build the scored hexagon grid for the pilot town.

Usage: python -m pipeline.build_grid [config/pilot.yaml]
Output: output/grid.geojson (one H3 hexagon per row with sub-scores and total score)

Steps
1. Coastline = the town's border that is not shared with a neighbouring town (IBGE BC25).
2. Hexagons (H3) covering land within the max distance to the sea.
3. Hard filters: distance to sea, elevation band, built share.
4. Sub-scores 0..1 and a weighted total 0..100.
"""
import sys
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import rasterio
import yaml
from shapely import wkb
from shapely.geometry import Polygon
from shapely.ops import unary_union

RAW = Path("data/raw")
OUT = Path("output")
METRIC = "EPSG:31982"  # SIRGAS 2000 / UTM 22S, metres
WGS = "EPSG:4326"


def clip01(x):
    return np.clip(x, 0.0, 1.0)


def load_town(code):
    m = gpd.read_file(RAW / "bc25_sc_2020-10-01.gpkg", layer="lml_municipio_a")
    m["geocodigo"] = m["geocodigo"].astype(str)
    town = m[m["geocodigo"] == str(code)].to_crs(METRIC)
    others = m[m["geocodigo"] != str(code)].to_crs(METRIC)
    others = others[others.intersects(town.union_all().buffer(2000))]
    # Municipal polygons include bay water (Governador Celso Ramos holds 34 km² of the Baía Norte):
    # cut out the ocean and the bays so only land is left.
    sea = big_water(town.union_all().envelope.buffer(5000))
    if not sea.is_empty:
        town = town.assign(geometry=town.geometry.difference(sea))
        others = others.assign(geometry=others.geometry.difference(sea))
    return town, others


def big_water(area_metric):
    """Ocean and bays (BC25 water bodies over 50 km²) inside an area, in metres."""
    bounds = tuple(gpd.GeoSeries([area_metric], crs=METRIC).to_crs(WGS).total_bounds)
    w = gpd.read_file(RAW / "bc25_sc_2020-10-01.gpkg", layer="hid_massa_dagua_a", bbox=bounds).to_crs(METRIC)
    return unary_union(list(w.geometry[w.area > 50_000_000]))


def coastline(town, others):
    """Town border that touches the sea.

    BC25 has no sea polygon, so the sea is what is left of a box around the town once all
    municipalities are removed. Small leftovers (gaps between approximate borders) are dropped.
    """
    t = town.union_all()
    box = t.envelope.buffer(5000)
    rest = box.difference(unary_union([t, others.union_all()]))
    parts = rest.geoms if hasattr(rest, "geoms") else [rest]
    sea = [p for p in parts if p.area > 2_000_000]
    # Neighbouring municipal polygons can include bay water (Florianópolis covers part of the Baía Norte),
    # so also take the large BC25 water bodies (ocean, bays) as sea. Without this the southern shore
    # (Caieira do Norte, Praia do Antenor) was not seen as coast.
    sea = unary_union(sea + [big_water(box)])
    coast = t.boundary.intersection(sea.buffer(50))
    return gpd.GeoSeries([coast], crs=METRIC)


def hexagons(area_wgs, res):
    cells = set()
    geoms = area_wgs.geoms if hasattr(area_wgs, "geoms") else [area_wgs]
    for g in geoms:
        shape = h3.geo_to_h3shape(g.__geo_interface__)
        cells |= set(h3.h3shape_to_cells(shape, res))
    rows = []
    for c in cells:
        ring = [(lng, lat) for lat, lng in h3.cell_to_boundary(c)]
        rows.append({"h3": c, "geometry": Polygon(ring)})
    return gpd.GeoDataFrame(rows, crs=WGS)


def read_parquet_geo(path):
    df = pd.read_parquet(path)
    geom = df["geometry"].apply(lambda b: wkb.loads(bytes(b)))
    return gpd.GeoDataFrame(df.drop(columns=["geometry"]), geometry=geom, crs=WGS)


def nearest_distance(points_gdf, targets_gdf):
    if len(targets_gdf) == 0:
        return pd.Series(np.inf, index=points_gdf.index)
    j = gpd.sjoin_nearest(points_gdf[["geometry"]], targets_gdf[["geometry"]], distance_col="d")
    return j.groupby(level=0)["d"].min().reindex(points_gdf.index)


def main(cfg_path="config/pilot.yaml"):
    cfg = yaml.safe_load(open(cfg_path))
    code = cfg["town"]["ibge_code"]
    hf = cfg["hard_filters"]
    W = cfg["weights"]
    OUT.mkdir(exist_ok=True)

    print("coastline")
    town, others = load_town(code)
    coast = coastline(town, others)
    land = town.union_all()
    reach = max(cfg["grid"].get("analysis_distance_m", 0), hf["max_distance_to_sea_m"])
    strip = coast.buffer(reach).union_all().intersection(land)

    print("hexagons")
    strip_wgs = gpd.GeoSeries([strip], crs=METRIC).to_crs(WGS).iloc[0]
    g = hexagons(strip_wgs, cfg["grid"]["h3_resolution"]).to_crs(METRIC)
    g = g[g.centroid.within(land)].reset_index(drop=True)
    cent = gpd.GeoDataFrame(geometry=g.centroid, crs=METRIC)
    g["dist_sea_m"] = cent.distance(coast.iloc[0]).round(0)

    print("elevation")
    dem_files = sorted(RAW.glob("Copernicus_DSM_*.tif"))
    cw = cent.to_crs(WGS)
    elev = np.full(len(g), np.nan)
    for f in dem_files:
        with rasterio.open(f) as src:
            vals = np.array([v[0] for v in src.sample(zip(cw.geometry.x, cw.geometry.y))], dtype=float)
            b = src.bounds
            inside = (cw.geometry.x >= b.left) & (cw.geometry.x <= b.right) & (cw.geometry.y >= b.bottom) & (cw.geometry.y <= b.top)
            elev[inside.values] = vals[inside.values]
    g["elevation_m"] = np.round(elev, 1)

    print("buildings")
    bld = read_parquet_geo(RAW / "buildings.parquet").to_crs(METRIC)
    bld["floors"] = bld["num_floors"]
    bld.loc[bld["floors"].isna() & bld["height"].notna(), "floors"] = (bld["height"] / 3).round()
    inter = gpd.overlay(g[["h3", "geometry"]], bld[["geometry"]], how="intersection", keep_geom_type=True)
    built = inter.assign(a=inter.area).groupby("h3")["a"].sum()
    g["built_share"] = (g["h3"].map(built).fillna(0) / g.area).clip(0, 1).round(3)
    bc = gpd.sjoin(gpd.GeoDataFrame(geometry=bld.centroid, crs=METRIC), g[["h3", "geometry"]], predicate="within")
    g["buildings"] = g["h3"].map(bc.groupby("h3").size()).fillna(0).astype(int)
    g["dist_building_m"] = nearest_distance(cent, bld).round(0)

    # densification pressure: buildings and tall buildings within ~500 m
    ring = gpd.GeoDataFrame(geometry=cent.buffer(500), crs=METRIC)
    near = gpd.sjoin(gpd.GeoDataFrame({"floors": bld["floors"]}, geometry=bld.centroid, crs=METRIC), ring, predicate="within")
    g["buildings_500m"] = near.groupby("index_right").size().reindex(g.index).fillna(0).astype(int)
    # very few buildings carry a height here, so large footprints stand in for apartment blocks
    big = gpd.GeoDataFrame(geometry=bld.loc[bld.area >= 250].centroid, crs=METRIC)
    nb = gpd.sjoin(big, ring, predicate="within")
    g["large_buildings_500m"] = nb.groupby("index_right").size().reindex(g.index).fillna(0).astype(int)

    print("addresses (census 2022)")
    ad = pd.read_csv(RAW / f"{code}.csv", sep=";")
    ad = gpd.GeoDataFrame(ad, geometry=gpd.points_from_xy(ad.LONGITUDE, ad.LATITUDE), crs=WGS).to_crs(METRIC)
    ac = gpd.sjoin(ad[["geometry"]], gpd.GeoDataFrame({"i": g.index}, geometry=cent.buffer(500), crs=METRIC), predicate="within")
    g["addresses_500m"] = ac.groupby("i").size().reindex(g.index).fillna(0).astype(int)

    print("water and sewage (census tracts)")
    tr = gpd.read_file(RAW / "SC_setores_CD2022.gpkg", where=f"CD_MUN = '{code}'").to_crs(METRIC)
    hh = pd.read_csv(RAW / "Agregados_por_setores_caracteristicas_domicilio2_BR_20250417.csv", sep=";",
                     usecols=["setor", "V00111", "V00118", "V00309", "V00310"], dtype={"setor": str})
    for c in ["V00111", "V00118", "V00309", "V00310"]:
        hh[c] = pd.to_numeric(hh[c], errors="coerce")
    tot = hh["V00111"] + hh["V00118"]
    hh["water_share"] = hh["V00111"] / tot
    hh["sewer_share"] = (hh["V00309"] + hh["V00310"]) / tot
    tr = tr.merge(hh[["setor", "water_share", "sewer_share"]], left_on="CD_SETOR", right_on="setor", how="left")
    jt = gpd.sjoin(cent, tr[["CD_SETOR", "water_share", "sewer_share", "geometry"]], predicate="within")
    jt = jt[~jt.index.duplicated()]
    g["census_tract"] = jt["CD_SETOR"].reindex(g.index)
    g["water_share"] = jt["water_share"].reindex(g.index).round(2)
    g["sewer_share"] = jt["sewer_share"].reindex(g.index).round(2)

    print("roads")
    rd = read_parquet_geo(RAW / "roads.parquet")
    rd = rd[rd["subtype"] == "road"].to_crs(METRIC)
    rd = rd[~rd["class"].isin(["footway", "path", "steps", "cycleway", "pedestrian"])]
    surf = rd["road_surface"].apply(lambda v: v[0]["value"] if v is not None and len(v) else None)
    big = rd["class"].isin(["motorway", "trunk", "primary", "secondary"])
    g["dist_road_m"] = nearest_distance(cent, rd).round(0)
    g["dist_paved_road_m"] = nearest_distance(cent, rd[(surf == "paved") | big]).round(0)
    g["dist_main_road_m"] = nearest_distance(cent, rd[big]).round(0)

    print("services")
    pl = read_parquet_geo(RAW / "places.parquet").to_crs(METRIC)
    cat = pl["basic_category"].fillna("")
    name = pl["names"].apply(lambda n: (n or {}).get("primary") or "")
    conf = pl["confidence"].fillna(0)
    # Overture's "hospital" category also holds clinics; keep real hospitals only
    hosp = pl[(cat == "hospital") & name.str.contains("hospital", case=False) & (conf >= 0.6)]
    shops = pl[cat.str.contains("food_and_beverage_store|grocery|supermarket|convenience|shopping") & (conf >= 0.5)]
    food = pl[cat.str.contains("restaurant|casual_eatery|cafe|bar|bakery") & (conf >= 0.5)]
    g["dist_hospital_km"] = (nearest_distance(cent, hosp) / 1000).round(1)
    g["dist_supermarket_km"] = (nearest_distance(cent, shops) / 1000).round(1)
    ring2 = gpd.GeoDataFrame({"i": g.index}, geometry=cent.buffer(2000), crs=METRIC)
    for name, pts in [("shops_2km", shops), ("restaurants_2km", food)]:
        j = gpd.sjoin(pts[["geometry"]], ring2, predicate="within")
        g[name] = j.groupby("i").size().reindex(g.index).fillna(0).astype(int)

    print("scores")
    S = pd.DataFrame(index=g.index)
    S["elevation"] = clip01(g["elevation_m"] / hf["max_elevation_m"])  # the site recomputes this when the elevation filter moves
    S["unbuilt"] = 1 - g["built_share"]
    S["electricity"] = clip01(1 - (g["dist_building_m"] - 100) / 400)          # proxy
    S["water"] = g["water_share"].fillna(0)
    S["sewage"] = clip01(g["sewer_share"].fillna(0))
    S["road_access"] = 0.5 * clip01(1 - (g["dist_road_m"] - 50) / 450) + 0.5 * clip01(1 - (g["dist_paved_road_m"] - 100) / 900)
    S["hospital"] = clip01(1 - (g["dist_hospital_km"] - 5) / 25)
    S["amenities"] = 0.5 * clip01(g["shops_2km"] / 15) + 0.5 * clip01(g["restaurants_2km"] / 20)
    dens = clip01(g["addresses_500m"] / 400)
    tall = clip01(g["large_buildings_500m"] / 30)
    S["low_densification"] = 1 - (0.6 * dens + 0.4 * tall)
    wsum = sum(W.values())
    g["score"] = (sum(S[k] * w for k, w in W.items()) / wsum * 100).round(0)
    for k in W:
        g[f"s_{k}"] = S[k].round(2)

    g["passes"] = (
        (g["dist_sea_m"] <= hf["max_distance_to_sea_m"])
        & g["elevation_m"].between(hf["min_elevation_m"], hf["max_elevation_m"])
        & (g["built_share"] <= hf["max_built_share"])
    )
    # score is kept for every hexagon; `passes` holds the default filters and the site can change them
    out = g.to_crs(WGS)
    out.to_file(OUT / "grid.geojson", driver="GeoJSON")
    gpd.GeoSeries([coast.iloc[0]], crs=METRIC).to_crs(WGS).to_file(OUT / "coast.geojson", driver="GeoJSON")
    print(f"{len(g)} hexagons, {int(g['passes'].sum())} pass the hard filters")
    print(g.loc[g["passes"], "score"].describe().round(1).to_string())


if __name__ == "__main__":
    main(*sys.argv[1:])
