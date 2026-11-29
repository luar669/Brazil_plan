"""Real estate context per zone: neighbourhood names, local agencies and portal search links.

Usage: python -m pipeline.market [config/pilot.yaml]   (run after build_grid)
Outputs:
- output/agencies.geojson       real estate agencies and brokers (Overture places) with website and phone
- market/neighbourhoods.json    neighbourhood name per hexagon, and portal search links per neighbourhood
- market/agency_sites.csv       agency websites to feed the listing collector (pipeline.listings)
The market/ files are small and kept in git, so the listing collector can run without the 1 GB of raw data.
"""
import json
import re
import sys
import unicodedata
import urllib.parse as up
from pathlib import Path

import geopandas as gpd
import pandas as pd
import yaml

from pipeline.build_grid import METRIC, WGS, RAW, OUT, read_parquet_geo, load_town

MARKET = Path("market")

SKIP_HOSTS = {
    "instagram.com", "facebook.com", "linktr.ee", "wa.me", "api.whatsapp.com", "airbnb.com", "google.com",
    "youtube.com", "bit.ly", "booking.com", "tiktok.com", "linkedin.com", "beacons.ai", "linkbio.co",
}


def slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def host_of(url: str) -> str:
    u = url if "//" in url else "http://" + url
    return up.urlparse(u).netloc.lower().removeprefix("www.")


def portal_links(town: str, uf: str, uf_name: str, hood: str | None):
    t, h = slug(town), slug(hood) if hood else None
    links = {
        "ZAP Imóveis": f"https://www.zapimoveis.com.br/venda/imoveis/{uf.lower()}+{t}" + (f"++{h}" if h else "") + "/",
        "VivaReal": f"https://www.vivareal.com.br/venda/{slug(uf_name)}/{t}/",
        "Casa Mineira": f"https://www.casamineira.com.br/venda/imovel/" + (f"{h}_" if h else "") + f"{t}_{uf.lower()}",
        "OLX": "https://www.olx.com.br/imoveis/venda/estado-" + uf.lower() + "?q=" + up.quote_plus(f"{hood + ' ' if hood else ''}{town}"),
        "Leilões Caixa": f"https://www.leilaoimovel.com.br/caixa/imoveis-caixa-em-{t}-{uf.lower()}",
    }
    if h:
        links["Imovelweb"] = f"https://www.imovelweb.com.br/imoveis-venda-{h}.html"
    return links


def main(cfg_path="config/pilot.yaml"):
    cfg = yaml.safe_load(open(cfg_path))
    town_name = cfg["town"]["name"]
    town, _ = load_town(cfg["town"]["ibge_code"])
    land = town.union_all()
    grid = gpd.read_file(OUT / "grid.geojson").to_crs(METRIC)

    print("neighbourhoods")
    dv = read_parquet_geo(RAW / "divisions.parquet")
    dv["name"] = dv["names"].apply(lambda n: (n or {}).get("primary"))
    dv = dv[dv["subtype"].isin(["macrohood", "neighborhood", "microhood"])].to_crs(METRIC)
    dv = dv[dv.within(land.buffer(300))][["name", "geometry"]]
    cent = gpd.GeoDataFrame({"h3": grid["h3"]}, geometry=grid.centroid, crs=METRIC)
    j = gpd.sjoin_nearest(cent, dv, distance_col="d")
    j = j[~j.index.duplicated()]
    hood_of = dict(zip(j["h3"], j["name"]))
    hoods = sorted(set(hood_of.values()))
    out = {
        "hex_to_hood": hood_of,
        "hoods": {h: portal_links(town_name, "SC", "Santa Catarina", h) for h in hoods},
        "town_links": portal_links(town_name, "SC", "Santa Catarina", None),
    }
    MARKET.mkdir(exist_ok=True)
    (MARKET / "neighbourhoods.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"  {len(hoods)} neighbourhoods: {', '.join(hoods)}")

    print("agencies")
    mk = cfg.get("market", {})
    wide = RAW / "places_wide.parquet"
    pl = read_parquet_geo(wide if wide.exists() else RAW / "places.parquet").to_crs(METRIC)
    cat = pl["basic_category"].fillna("") + " " + pl["taxonomy"].apply(lambda t: (t or {}).get("primary") or "")
    ag = pl[cat.str.contains("real_estate|home_developer|property_management|apartment_agent|land_surveying") & (pl["confidence"].fillna(0) >= 0.3)].copy()
    ag = ag[ag.distance(land) <= mk.get("agency_radius_km", 15) * 1000]
    ag["name"] = ag["names"].apply(lambda n: (n or {}).get("primary"))
    ag = ag[ag["name"].notna() & ~ag["name"].str.contains("secretaria|prefeitura|governo|câmara municipal", case=False)]
    ag["website"] = ag["websites"].apply(lambda w: w[0] if w is not None and len(w) else None)
    ag["phone"] = ag["phones"].apply(lambda w: w[0] if w is not None and len(w) else None)
    ag["km_to_town"] = (ag.distance(land) / 1000).round(1)
    ag = ag.sort_values("confidence", ascending=False).drop_duplicates("name")
    ag[["name", "website", "phone", "km_to_town", "geometry"]].to_crs(WGS).to_file(OUT / "agencies.geojson", driver="GeoJSON")
    sites = ag.dropna(subset=["website"]).copy()
    sites["host"] = sites["website"].apply(host_of)
    sites = sites[~sites["host"].isin(SKIP_HOSTS) & (sites["host"] != "")]
    sites = sites.sort_values("km_to_town").drop_duplicates("host")
    sites["kind"] = "agency"
    agg = pd.DataFrame(mk.get("aggregators", []))
    if len(agg):
        agg["website"] = "https://" + agg["host"]
        agg["km_to_town"] = 0.0
        agg["kind"] = "aggregator"
        sites = pd.concat([agg, sites[~sites["host"].isin(agg["host"])]], ignore_index=True)
    sites[["host", "name", "website", "km_to_town", "kind"]].to_csv(MARKET / "agency_sites.csv", index=False)
    print(f"  {len(ag)} agencies, {int((sites['kind'] == 'agency').sum())} with their own website, "
          f"{int((sites['kind'] == 'aggregator').sum())} aggregators")


if __name__ == "__main__":
    main(*sys.argv[1:])
