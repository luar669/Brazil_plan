"""Price analysis and development potential.

Usage: python -m pipeline.valuation [config/pilot.yaml]
Run after `listings match` and `history` (and before `build_site`).

1. Price per m² of every listing for sale = asking price / area. Land and houses use the lot area when the page
   gives it, apartments the built area. Each listing is compared only with listings of the same type.
2. Medians and standard deviations per type, for the city (pilot town) and the region (config `region.towns`).
   Extreme values (more than 4 times off the median and outside 3 x the interquartile range) are left out of
   these statistics so a typo cannot move them; such listings are marked "check data" instead of being flagged.
3. Purchase opportunity: price per m² at least `valuation.opportunity_sd` (1) standard deviation below the city
   median or the region median. Needs at least `valuation.min_sample` comparable listings.
4. Availability flags: price history (we saw the price more than once, or the Internet Archive had an older
   copy) and development history (census 2010 vs 2022 households around the property).
5. Potential future property: empty or lightly built land (or a small, one-floor house) next to a paved road,
   in an area where households grew between 2010 and 2022.

Outputs
- output/valuation.json            medians, standard deviations, counts, trends and benchmarks
- output/valuation_listings.csv    every listing in the region with its price per m² and flags (open in Excel)
- output/potential.csv             development potential per hexagon
- output/listings.geojson          the map layer, with the price fields and flags added
- output/buildings.geojson         adds `redevelop` to buildings that are small houses on open land
"""
import datetime as dt
import json
import math
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import yaml

OUT = Path("output")
MARKET = Path("market")
CURRENT = MARKET / "listings" / "current.json"
HIST = MARKET / "listings" / "history.csv"


# ---------------------------------------------------------------- statistics
def robust_stats(values):
    """Median, standard deviation and the fences used to drop extreme values.

    A value is dropped only when it is both outside 3 x the interquartile range (log scale) and more than 4 times
    away from the median, so a tight market does not turn a real bargain into a "typo".
    """
    v = np.asarray([x for x in values if x and x > 0], dtype=float)
    if len(v) == 0:
        return {"n": 0}
    lv = np.log(v)
    q1, q3 = np.percentile(lv, [25, 75])
    med = float(np.median(lv))
    lo = min(q1 - 3 * (q3 - q1), med - math.log(4))
    hi = max(q3 + 3 * (q3 - q1), med + math.log(4))
    keep = v[(lv >= lo) & (lv <= hi)]
    return {
        "n": int(len(keep)), "n_dropped": int(len(v) - len(keep)),
        "median": float(np.median(keep)), "sd": float(np.std(keep, ddof=1)) if len(keep) > 1 else None,
        "mean": float(np.mean(keep)), "p25": float(np.percentile(keep, 25)), "p75": float(np.percentile(keep, 75)),
        "fence_low": float(math.exp(lo)), "fence_high": float(math.exp(hi)),
        # on the log scale, so "1 sd below" is a fixed percentage below the median even when prices are skewed
        "log_median": float(np.median(np.log(keep))),
        "log_sd": float(np.std(np.log(keep), ddof=1)) if len(keep) > 1 else None,
    }


def price_m2(row):
    """Asking price per m². Returns (value, basis)."""
    p, a, amin = row.get("price_brl"), row.get("area_m2"), row.get("area_min_m2")
    if not p or p <= 0:
        return None, None
    if row.get("type") == "apartment":
        area = amin if amin and amin >= 15 else a  # apartment pages list built and total area; take the built one
        basis = "built area"
    else:
        area, basis = a, "lot area" if row.get("type") in ("land", "house") else "area"
        if row.get("type") == "house" and row.get("source") == "chavesnamao":
            basis = "built area"  # the portal's single area field is the house's built area in most listings
    if not area or area < 15:
        return None, None
    return p / area, basis


def load_listings(cfg):
    rows = list(json.loads(CURRENT.read_text()).values()) if CURRENT.exists() else []
    cur = pd.DataFrame(rows, columns=None if rows else ["url"])
    for c in ("price_brl", "area_m2", "area_min_m2", "archived_price_brl", "appraisal_brl"):
        cur[c] = pd.to_numeric(cur[c], errors="coerce") if c in cur else np.nan
    for c in ("town", "type", "purpose", "status", "source"):
        if c not in cur:
            cur[c] = None
    cur["town"] = cur["town"].fillna(cfg["town"]["name"])  # runs before the region existed only kept the town
    cur = cur[(cur["status"].fillna("listed") == "listed") & (cur["purpose"].fillna("sale") == "sale")].copy()
    cur["price_m2"], cur["price_m2_basis"] = np.nan, None
    if len(cur):
        pm = cur.apply(lambda r: price_m2(r.to_dict()), axis=1, result_type="expand")
        cur["price_m2"], cur["price_m2_basis"] = pd.to_numeric(pm[0], errors="coerce"), pm[1]
    return cur


def price_history(cur):
    """Per URL: first known price (archive or first observation), latest price, change and number of prices seen."""
    if not HIST.exists() or cur.empty:
        return pd.DataFrame(columns=["first_price", "first_date", "last_price", "distinct_prices"])
    h = pd.read_csv(HIST, dtype=str)
    h["price_brl"] = pd.to_numeric(h["price_brl"], errors="coerce")
    h = h.dropna(subset=["price_brl"]).sort_values("seen_at")
    g = h.groupby("url")
    out = pd.DataFrame({"first_price": g["price_brl"].first(), "first_date": g["seen_at"].first(),
                        "last_price": g["price_brl"].last(), "distinct_prices": g["price_brl"].nunique()})
    return out


def trend(cur, town, typ):
    """Median price per m² by month of first sighting, for one town and type: change from first to last month."""
    if HIST.exists():
        h = pd.read_csv(HIST, dtype=str)
        h = h[(h.get("town", pd.Series(dtype=str)).fillna(town) == town) & (h["type"] == typ)].copy()
        if not h.empty:
            for c in ("price_brl", "area_m2", "area_min_m2"):
                h[c] = pd.to_numeric(h.get(c), errors="coerce")
            h["price_m2"] = h.apply(lambda r: price_m2(r.to_dict())[0], axis=1)
            h["month"] = h["seen_at"].str[:7]
            m = h.dropna(subset=["price_m2"]).groupby("month")["price_m2"].median()
            if len(m) >= 2:
                return {"from": m.index[0], "to": m.index[-1], "change": float(m.iloc[-1] / m.iloc[0] - 1),
                        "months": int(len(m))}
    return None


# ---------------------------------------------------------------- development potential
def hex_potential(cfg):
    dcfg = cfg.get("development", {})
    grid = gpd.read_file(OUT / "grid.geojson")
    hist = pd.read_csv(OUT / "history.csv").set_index("h3") if (OUT / "history.csv").exists() else pd.DataFrame()
    bld = gpd.read_file(OUT / "buildings.geojson")
    per = bld.groupby("h3").agg(fp_median=("area_m2", "median"), floors_max=("floors", "max"))
    g = grid.drop(columns="geometry").set_index("h3").join(per).join(hist)
    if "hh_growth" not in g:
        g["hh_growth"], g["development_history"] = np.nan, False
    g["development_history"] = g["development_history"].fillna(False).astype(bool)
    growth_ref = g["hh_growth"].median()
    vacant = (g["built_share"] < dcfg.get("vacant_built_share", 0.05)) | (g["buildings"].fillna(0) == 0)
    small = (g["fp_median"] < dcfg.get("small_footprint_m2", 90)) & (g["floors_max"].fillna(1) <= 1)
    low = (g["built_share"] < dcfg.get("low_built_share", 0.15)) & small
    road = g["dist_paved_road_m"] <= dcfg.get("max_paved_road_m", 300)
    dry = g["elevation_m"] >= cfg["hard_filters"]["min_elevation_m"]
    growing = g["hh_growth"] >= max(growth_ref, 0)
    # without census history, demand comes from the neighbours: more addresses around than the median hexagon
    busy = g["addresses_500m"] >= g["addresses_500m"].median()
    demand = np.where(g["development_history"], growing, busy)
    g["land_use"] = np.select([vacant, low], ["empty", "under-built"], "built")
    g["potential_future"] = (vacant | low) & road & dry & demand
    reasons = []
    for h, r in g.iterrows():
        rs = []
        if r["land_use"] != "built":
            rs.append("empty land" if r["land_use"] == "empty" else "small one-floor houses on mostly open land")
        if pd.notna(r["dist_paved_road_m"]) and r["dist_paved_road_m"] <= dcfg.get("max_paved_road_m", 300):
            rs.append(f"paved road {r['dist_paved_road_m']:.0f} m")
        if r["development_history"] and pd.notna(r["hh_growth"]):
            rs.append(f"households 2010-2022 {r['hh_growth']:+.0%}")
        elif not r["development_history"]:
            rs.append("no census history; demand from addresses nearby")
        reasons.append("; ".join(rs))
    g["potential_reason"] = reasons
    cols = ["land_use", "potential_future", "potential_reason", "development_history", "hh_2010", "hh_2022",
            "dwellings_2022", "hh_growth", "fp_median", "floors_max"]
    g[[c for c in cols if c in g]].to_csv(OUT / "potential.csv")
    # buildings: small one-floor house with open land around, in a growing or busy hexagon
    bld["redevelop"] = ((bld["area_m2"] < dcfg.get("small_footprint_m2", 90)) & (bld["floors"].fillna(1) <= 1)
                        & (bld["open_around"] >= 0.8) & bld["h3"].map(pd.Series(demand, index=g.index)).fillna(False).astype(bool))
    bld.to_file(OUT / "buildings.geojson", driver="GeoJSON")
    return g, growth_ref, int(bld["redevelop"].sum())


# ---------------------------------------------------------------- main
def main(cfg_path="config/pilot.yaml"):
    cfg = yaml.safe_load(open(cfg_path))
    vcfg = cfg.get("valuation", {})
    k_sd, n_min = vcfg.get("opportunity_sd", 1.0), vcfg.get("min_sample", 5)
    town = cfg["town"]["name"]
    region = cfg.get("region", {}).get("towns", [town])

    g, growth_ref, n_redevelop = hex_potential(cfg)
    cur = load_listings(cfg)
    cur = cur[cur["town"].isin(region)].copy()
    cur = cur.join(price_history(cur), on="url")
    for c in ("first_price", "distinct_prices", "first_date"):
        if c not in cur:
            cur[c] = np.nan

    stats = {"city": {}, "region": {}}
    types = vcfg.get("types", ["land", "house", "apartment"])
    by_town_stats = {t: {typ: robust_stats(cur.loc[(cur["type"] == typ) & (cur["town"] == t), "price_m2"]) for typ in types}
                     for t in region}
    for typ in types:
        stats["city"][typ] = dict(by_town_stats.get(town, {}).get(typ) or
                                  robust_stats(cur.loc[(cur["type"] == typ) & (cur["town"] == town), "price_m2"]))
        stats["region"][typ] = robust_stats(cur.loc[cur["type"] == typ, "price_m2"])
        stats["city"][typ]["trend"] = trend(cur, town, typ)
    by_town = {t: {typ: by_town_stats[t][typ].get("median") for typ in types} for t in region}
    log_scale = vcfg.get("opportunity_scale", "log") == "log"

    def compare(row, scope):
        # "city" means the listing's own town; "region" means all five towns together
        s = (by_town_stats.get(row["town"], {}) if scope == "city" else stats[scope]).get(row["type"]) or {}
        if pd.isna(row["price_m2"]) or s.get("n", 0) < n_min or not s.get("sd"):
            return pd.Series([None, None, None])
        if row["price_m2"] < s["fence_low"] or row["price_m2"] > s["fence_high"]:
            return pd.Series([None, None, "check data"])
        if log_scale and s.get("log_sd"):
            z = (math.log(row["price_m2"]) - s["log_median"]) / s["log_sd"]
        else:
            z = (row["price_m2"] - s["median"]) / s["sd"]
        return pd.Series([z, row["price_m2"] / s["median"] - 1, None])

    if len(cur):
        cur[["z_city", "vs_city_median", "check_city"]] = cur.apply(compare, axis=1, args=("city",))
        cur[["z_region", "vs_region_median", "check_region"]] = cur.apply(compare, axis=1, args=("region",))
    else:
        for c in ("z_city", "vs_city_median", "check_city", "z_region", "vs_region_median", "check_region"):
            cur[c] = None
    zc, zr = pd.to_numeric(cur["z_city"], errors="coerce"), pd.to_numeric(cur["z_region"], errors="coerce")
    cur["opportunity_city"] = zc <= -k_sd
    cur["opportunity_region"] = zr <= -k_sd
    cur["opportunity"] = cur["opportunity_city"] | cur["opportunity_region"]
    cur["check_data"] = cur["check_city"].notna() | cur["check_region"].notna()
    # price history flag and change
    first = cur["archived_price_brl"].where(cur["archived_price_brl"].notna(), cur["first_price"])
    cur["price_history"] = (pd.to_numeric(cur["distinct_prices"], errors="coerce").fillna(0) > 1) | cur["archived_price_brl"].notna()
    cur["price_change"] = np.where(cur["price_history"], cur["price_brl"] / first - 1, np.nan)
    # development: property-level and area-level
    ratio = cur["area_min_m2"] / cur["area_m2"]
    cur["small_on_large_lot"] = (cur["type"] == "house") & (ratio < 0.25)

    # tie map listings (pilot town) to their hexagon's development data
    lst_path = OUT / "listings.geojson"
    lst = gpd.read_file(lst_path) if lst_path.exists() else gpd.GeoDataFrame({"url": []}, geometry=[], crs="EPSG:4326")
    keep = ["price_m2", "price_m2_basis", "z_city", "z_region", "vs_city_median", "vs_region_median", "opportunity",
            "opportunity_city", "opportunity_region", "check_data", "price_history", "price_change", "small_on_large_lot"]
    if len(lst):
        lst = lst.drop(columns=[c for c in keep + ["development_history", "potential_future", "potential_reason"] if c in lst])
        lst = lst.merge(cur[["url"] + keep], on="url", how="left")
        hx = g.reindex(lst["h3"])
        lst["development_history"] = hx["development_history"].fillna(False).astype(bool).values
        area_pot = hx["potential_future"].fillna(False).astype(bool).values
        lst["potential_future"] = area_pot | (lst["type"] == "land").values | lst["small_on_large_lot"].fillna(False).astype(bool).values
        lst["potential_reason"] = [
            "; ".join(x for x in [
                "buildable lot" if t == "land" else None,
                "small house on a large lot" if s is True else None,
                ("area: " + r) if a else None] if x)
            for t, s, a, r in zip(lst["type"], lst["small_on_large_lot"], area_pot, hx["potential_reason"].fillna(""))]
        lst.to_file(lst_path, driver="GeoJSON")
        cur = cur.merge(lst[["url", "development_history", "potential_future", "potential_reason"]], on="url", how="left")
    else:
        cur["development_history"], cur["potential_future"], cur["potential_reason"] = False, cur["type"] == "land", None

    cols = ["town", "type", "source", "agency", "title", "price_brl", "area_m2", "area_min_m2", "price_m2", "price_m2_basis",
            "vs_city_median", "z_city", "vs_region_median", "z_region", "opportunity", "opportunity_city",
            "opportunity_region", "check_data", "price_history", "price_change", "development_history",
            "potential_future", "potential_reason", "appraisal_brl", "neighbourhood", "first_seen", "url"]
    for c in cols:
        if c not in cur:
            cur[c] = None
    cur.sort_values(["opportunity", "z_city"], ascending=[False, True])[cols].to_csv(OUT / "valuation_listings.csv", index=False)

    bench = yaml.safe_load(open(MARKET / "benchmarks.yaml")) if (MARKET / "benchmarks.yaml").exists() else {}
    summary = {
        "built": dt.date.today().isoformat(), "town": town, "region": region,
        "region_name": cfg.get("region", {}).get("name"), "opportunity_sd": k_sd, "min_sample": n_min,
        "opportunity_scale": "log" if log_scale else "linear", "stats_by_town": by_town_stats,
        "stats": stats, "median_by_town": by_town,
        "counts": {
            "listings_region": int(len(cur)), "listings_city": int((cur["town"] == town).sum()),
            "with_price_m2": int(cur["price_m2"].notna().sum()), "opportunities": int(cur["opportunity"].sum()),
            "check_data": int(cur["check_data"].sum()), "with_price_history": int(cur["price_history"].sum()),
            "by_source": {str(k): int(v) for k, v in cur["source"].fillna("agency").value_counts().items()},
            "hexagons": int(len(g)), "hexagons_potential": int(g["potential_future"].sum()),
            "hexagons_dev_history": int(g["development_history"].sum()), "buildings_redevelop": n_redevelop,
        },
        "availability": {
            "price_history": bool(cur["price_history"].any()),
            "development_history": bool(g["development_history"].any()),
            "construction_year": False,
        },
        "household_growth_median": None if pd.isna(growth_ref) else float(growth_ref),
        "benchmarks": bench.get("fipezap", []),
    }
    (OUT / "valuation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=float))
    print(f"valuation: {summary['counts']['listings_region']} region listings ({summary['counts']['listings_city']} in {town}), "
          f"{summary['counts']['with_price_m2']} with price per m², {summary['counts']['opportunities']} flagged as opportunities; "
          f"{summary['counts']['hexagons_potential']} hexagons and {n_redevelop} buildings with development potential")
    for scope in ("city", "region"):
        for typ, s in stats[scope].items():
            if s.get("n"):
                print(f"  {scope:6} {typ:9} n={s['n']:4}  median R$ {s['median']:,.0f}/m²  sd R$ {s['sd'] or 0:,.0f}")


if __name__ == "__main__":
    main(*sys.argv[1:])
