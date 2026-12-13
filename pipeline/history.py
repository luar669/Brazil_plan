"""Development history per hexagon: how many households lived there in 2010 and in 2022.

Usage: python -m pipeline.history [config/pilot.yaml]   (run after build_grid)
Output: output/history.csv with, per hexagon,
- hh_2010, hh_2022        occupied households (IBGE Census 2010 V001, Census 2022 v0007), spread over the
                          hexagon by area from the census tracts that cover it
- dwellings_2022          all dwellings in 2022 including empty and holiday homes (v0002)
- hh_growth               (hh_2022 - hh_2010) / hh_2010; None when there were almost no households in 2010
- development_history     True when both censuses cover the hexagon (the flag shown in the site)

Why the census: no open source gives the construction year of a building here. The census tells which
areas grew between 2010 and 2022, which is the best open proxy for recent development.
Tracts are much larger than hexagons, so treat these numbers as the trend of the surrounding area.
"""
import sys

import geopandas as gpd
import pandas as pd
import yaml

from pipeline.build_grid import METRIC, OUT, RAW

C2010 = RAW / "c2010"


def tracts_2010(code):
    mesh = gpd.read_file(next(C2010.glob("*.shp")))
    mesh = mesh[mesh["CD_GEOCODM"] == str(code)][["CD_GEOCODI", "geometry"]]
    basic = pd.read_csv(C2010 / "Basico_SC.csv", sep=";", encoding="latin-1", dtype={"Cod_setor": str}, decimal=",")
    basic = basic[["Cod_setor", "V001", "V002"]].rename(columns={"V001": "hh", "V002": "pop"})
    for c in ("hh", "pop"):
        basic[c] = pd.to_numeric(basic[c], errors="coerce")
    t = mesh.merge(basic, left_on="CD_GEOCODI", right_on="Cod_setor", how="left")
    return t[["hh", "pop", "geometry"]].to_crs(METRIC)


def tracts_2022(code):
    t = gpd.read_file(RAW / "SC_setores_CD2022.gpkg", where=f"CD_MUN='{code}'")
    t = t.rename(columns={"v0007": "hh", "v0001": "pop", "v0002": "dwellings"})
    for c in ("hh", "pop", "dwellings"):
        t[c] = pd.to_numeric(t[c], errors="coerce")
    return t[["hh", "pop", "dwellings", "geometry"]].to_crs(METRIC)


def spread(tracts, grid, cols):
    """Area-weighted share of each tract's counts that falls in each hexagon."""
    tracts = tracts.copy()
    tracts["t_area"] = tracts.area
    x = gpd.overlay(grid[["h3", "geometry"]], tracts, how="intersection", keep_geom_type=True)
    w = x.area / x["t_area"]
    out = pd.DataFrame({"h3": x["h3"]})
    for c in cols:
        out[c] = x[c].fillna(0) * w
    return out.groupby("h3")[cols].sum()


def main(cfg_path="config/pilot.yaml"):
    cfg = yaml.safe_load(open(cfg_path))
    code = cfg["town"]["ibge_code"]
    grid = gpd.read_file(OUT / "grid.geojson").to_crs(METRIC)
    a = spread(tracts_2010(code), grid, ["hh"]).rename(columns={"hh": "hh_2010"})
    b = spread(tracts_2022(code), grid, ["hh", "dwellings"]).rename(columns={"hh": "hh_2022", "dwellings": "dwellings_2022"})
    h = grid[["h3"]].set_index("h3").join(a).join(b)
    h["development_history"] = h["hh_2010"].notna() & h["hh_2022"].notna()
    base = h["hh_2010"].where(h["hh_2010"] >= 0.5)
    h["hh_growth"] = (h["hh_2022"] - h["hh_2010"]) / base
    h = h.round(3)
    h.to_csv(OUT / "history.csv")
    town_growth = (h["hh_2022"].sum() - h["hh_2010"].sum()) / max(h["hh_2010"].sum(), 1)
    print(f"history: {int(h['development_history'].sum())} of {len(h)} hexagons covered by both censuses; "
          f"households in the coastal strip {h['hh_2010'].sum():.0f} (2010) -> {h['hh_2022'].sum():.0f} (2022), "
          f"{town_growth:+.0%}")


if __name__ == "__main__":
    main(*sys.argv[1:])
