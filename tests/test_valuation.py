import json
import os

import geopandas as gpd
import pandas as pd
import pytest
import yaml
from shapely.geometry import Point, box

from pipeline import valuation
from pipeline.sources import caixa, chavesnamao


def test_robust_stats_drops_typos():
    s = valuation.robust_stats([1000, 1100, 1200, 1300, 1400, 5])  # 5 R$/m² is a typo
    assert s["n"] == 5 and s["n_dropped"] == 1
    assert s["median"] == 1200
    assert s["fence_low"] > 5


def test_price_m2_uses_built_area_for_apartments():
    assert valuation.price_m2({"type": "land", "price_brl": 300000, "area_m2": 600})[0] == 500
    v, basis = valuation.price_m2({"type": "apartment", "price_brl": 800000, "area_m2": 120, "area_min_m2": 80})
    assert v == 10000 and basis == "built area"
    assert valuation.price_m2({"type": "house", "price_brl": None, "area_m2": 100})[0] is None


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "output").mkdir()
    (tmp_path / "market" / "listings").mkdir(parents=True)
    grid = gpd.GeoDataFrame({
        "h3": ["a", "b"], "built_share": [0.02, 0.6], "buildings": [0, 30], "dist_paved_road_m": [100, 50],
        "elevation_m": [10, 10], "addresses_500m": [50, 400],
    }, geometry=[box(-48.60, -27.30, -48.59, -27.29), box(-48.59, -27.30, -48.58, -27.29)], crs="EPSG:4326")
    grid.to_file("output/grid.geojson", driver="GeoJSON")
    gpd.GeoDataFrame({"h3": ["b"], "area_m2": [60.0], "floors": [1.0], "open_around": [0.9]},
                     geometry=[Point(-48.585, -27.295)], crs="EPSG:4326").to_file("output/buildings.geojson", driver="GeoJSON")
    pd.DataFrame({"h3": ["a", "b"], "hh_2010": [1, 10], "hh_2022": [3, 11], "dwellings_2022": [4, 20],
                  "hh_growth": [2.0, 0.1], "development_history": [True, True]}).to_csv("output/history.csv", index=False)
    cur = {}
    prices = [500, 520, 480, 510, 495, 505, 300]  # the last one is about 7 SD below the city median
    for i, p in enumerate(prices):
        cur[f"u{i}"] = {"url": f"u{i}", "type": "land", "town": "Town", "price_brl": p * 1000, "area_m2": 1000,
                        "status": "listed", "purpose": "sale"}
    for i, p in enumerate([900, 950, 1000, 1050, 1100]):
        cur[f"r{i}"] = {"url": f"r{i}", "type": "land", "town": "Other", "price_brl": p * 1000, "area_m2": 1000,
                        "status": "listed", "purpose": "sale"}
    cur["far"] = {"url": "far", "type": "land", "town": "Elsewhere", "price_brl": 1, "area_m2": 1000}
    (tmp_path / "market/listings/current.json").write_text(json.dumps(cur))
    gpd.GeoDataFrame({"url": ["u6", "u0"], "type": ["land", "land"], "h3": ["a", "b"]},
                     geometry=[Point(-48.595, -27.295), Point(-48.585, -27.295)], crs="EPSG:4326").to_file("output/listings.geojson", driver="GeoJSON")
    cfg = {"town": {"name": "Town"}, "region": {"towns": ["Town", "Other"]}, "hard_filters": {"min_elevation_m": 1},
           "valuation": {"min_sample": 5, "opportunity_sd": 1.0, "opportunity_scale": "linear", "types": ["land"]}, "development": {}}
    (tmp_path / "cfg.yaml").write_text(yaml.safe_dump(cfg))
    return tmp_path


def test_flags_one_sd_below_median(workspace):
    valuation.main("cfg.yaml")
    t = pd.read_csv("output/valuation_listings.csv").set_index("url")
    assert "far" not in t.index  # outside the region
    assert bool(t.loc["u6", "opportunity_city"]) and bool(t.loc["u6", "opportunity"])
    assert not bool(t.loc["u0", "opportunity_city"])
    # the region mixes in a dearer town, so its spread is wide and the same listing is not 1 SD below it
    assert not bool(t.loc["u6", "opportunity_region"])
    assert t.loc["u6", "z_region"] < 0
    s = json.loads(open("output/valuation.json").read())
    assert s["stats"]["city"]["land"]["median"] == 500
    assert s["counts"]["listings_region"] == 12
    pot = pd.read_csv("output/potential.csv").set_index("h3")
    assert bool(pot.loc["a", "potential_future"]) and not bool(pot.loc["b", "potential_future"])
    lst = gpd.read_file("output/listings.geojson").set_index("url")
    assert bool(lst.loc["u6", "potential_future"])  # land is always a buildable lot


def test_log_scale_and_own_town_median(workspace):
    cfg = yaml.safe_load(open("cfg.yaml"))
    cfg["valuation"]["opportunity_scale"] = "log"
    open("cfg.yaml", "w").write(yaml.safe_dump(cfg))
    valuation.main("cfg.yaml")
    t = pd.read_csv("output/valuation_listings.csv").set_index("url")
    # each town is compared with its own median: Other's cheapest lot is close to Other's median, not Town's
    assert abs(t.loc["r2", "vs_city_median"]) < 1e-9
    assert abs(t.loc["r0", "vs_city_median"] + 0.1) < 1e-9  # 900 vs Other's 1000, not +80% vs Town's 500
    assert bool(t.loc["u6", "opportunity_city"])
    # 300 vs a region median near 510 is about 40% below: more than 1 sd of log price, so flagged on the log scale
    assert bool(t.loc["u6", "opportunity_region"])
    s = json.loads(open("output/valuation.json").read())
    assert s["opportunity_scale"] == "log" and s["stats_by_town"]["Other"]["land"]["median"] == 1000


def test_too_few_comparables_no_flag(workspace):
    cfg = yaml.safe_load(open("cfg.yaml"))
    cfg["valuation"]["min_sample"] = 50
    open("cfg.yaml", "w").write(yaml.safe_dump(cfg))
    valuation.main("cfg.yaml")
    t = pd.read_csv("output/valuation_listings.csv")
    assert not t["opportunity"].any()


def test_caixa_csv_parse():
    text = ("Lista de Imóveis da Caixa\n\n"
            " N° do imóvel;UF;Cidade;Bairro;Endereço;Preço;Valor de avaliação;Desconto;Descrição;Modalidade de venda;Link de acesso\n"
            "123;SC;GOVERNADOR CELSO RAMOS;PALMAS;RUA A, 1;250.000,00;400.000,00;37.5;Casa, 0.00 de área total, 70.00 de área privativa, 360.00 de área do terreno, 2 qto(s);Venda Online;https://venda-imoveis.caixa.gov.br/x?n=123\n"
            "124;SC;JOINVILLE;CENTRO;RUA B;100.000,00;150.000,00;33;Apartamento, 50.00 de área privativa;Leilão;https://x/124\n")
    recs = caixa.parse(text, ["Governador Celso Ramos"])
    assert len(recs) == 1
    r = recs[0]
    assert r["type"] == "house" and r["price_brl"] == 250000 and r["area_m2"] == 360 and r["area_min_m2"] == 70
    assert r["appraisal_brl"] == 400000 and r["town"] == "Governador Celso Ramos"


def test_chavesnamao_markdown_parse():
    md = ("# Terrenos à venda em Bombinhas\n\n"
          "1. **Terreno 450 m² em Mariscal** - R$ 690.000\n   https://www.chavesnamao.com.br/imovel/terreno-a-venda-sc-bombinhas-mariscal-450m2-RS690000/id-1/\n"
          "2. **Casa 3 quartos, 120 m², terreno 360 m²** - R$ 1.250.000,00\n   https://www.chavesnamao.com.br/imovel/casa-id-2/\n")
    recs = chavesnamao.from_text(md)
    assert len(recs) == 2
    assert recs[0]["price_brl"] == 690000 and recs[0]["area_m2"] == 450
    assert recs[1]["price_brl"] == 1250000 and recs[1]["area_m2"] == 360 and recs[1]["area_min_m2"] == 120
    assert recs[1]["bedrooms"] == 3


def test_chavesnamao_structured_parse():
    sc = {"pagination": {"page": 1, "totalPages": 9},
          "results": [{"id": "1", "title": "Terreno no Bombas", "transaction": "venda", "propertyType": "Terreno / Lote",
                       "url": "https://www.chavesnamao.com.br/imovel/terreno-a-venda-sc-bombinhas-bombas-RS172712/id-1/",
                       "priceBRL": 172712, "areaM2": 364,
                       "location": {"city": "Bombinhas", "state": "SC", "neighborhood": "Bombas"}}]}
    recs = chavesnamao.from_structured(sc)
    assert len(recs) == 1
    r = recs[0]
    assert r["price_brl"] == 172712 and r["area_m2"] == 364
    assert r["city"] == "Bombinhas" and r["state"] == "SC" and r["neighbourhood"] == "Bombas"
