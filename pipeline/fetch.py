"""Download all open data sources for the pilot town into data/raw/.

Usage: python -m pipeline.fetch [config/pilot.yaml]

Sources (all free, no API key):
- IBGE BC25 1:25,000 base map for Santa Catarina (municipal limits, health buildings, dense areas)
- IBGE CNEFE 2022 address points for the town
- IBGE Census 2022 tracts (geometry) and household characteristics (water, sewage)
- Copernicus DEM 30 m (elevation)
- Overture Maps buildings, places (POIs) and road segments (OSM, Google and Microsoft footprints)
"""
import os
import sys
import zipfile
import urllib.request
from pathlib import Path

import yaml

from pipeline import overture

RAW = Path("data/raw")

IBGE_FTP = "https://ftp.ibge.gov.br"
IBGE_GEOFTP = "https://geoftp.ibge.gov.br"
BC25_URL = f"{IBGE_GEOFTP}/cartas_e_mapas/bases_cartograficas_continuas/bc25/sc/versao2020/geopackage/bc25_sc_2020-10-01.zip"
CNEFE_URL = f"{IBGE_FTP}/Cadastro_Nacional_de_Enderecos_para_Fins_Estatisticos/Censo_Demografico_2022/Coordenadas_enderecos/Municipio/42_SC/{{code}}.zip"
AGG = f"{IBGE_FTP}/Censos/Censo_Demografico_2022/Agregados_por_Setores_Censitarios"
TRACTS_URL = f"{AGG}/malha_com_atributos/setores/gpkg/UF/SC/SC_setores_CD2022.gpkg"
HOUSEHOLD2_URL = f"{AGG}/Agregados_por_Setor_csv/Agregados_por_setores_caracteristicas_domicilio2_BR_20250417.zip"
DEM_URL = "https://copernicus-dem-30m.s3.amazonaws.com/{n}/{n}.tif"
# Census 2010, for the development history (households 2010 vs 2022 per census tract)
C2010_AGG_DIR = f"{IBGE_FTP}/Censos/Censo_Demografico_2010/Resultados_do_Universo/Agregados_por_Setores_Censitarios/"
C2010_MESH_URL = (f"{IBGE_GEOFTP}/organizacao_do_territorio/malhas_territoriais/malhas_de_setores_censitarios__divisoes_intramunicipais"
                  "/censo_2010/setores_censitarios_shp/sc/sc_setores_censitarios.zip")


def latest_in_dir(url: str, prefix: str) -> str:
    """IBGE renames its files when it republishes them (SC_20231030.zip, SC_20260615.zip...): pick the newest."""
    import re
    with urllib.request.urlopen(url, timeout=60) as r:
        page = r.read().decode("utf-8", "replace")
    names = sorted(set(re.findall(r'href="(' + re.escape(prefix) + r'_[0-9]{8}\.zip)"', page)))
    if not names:
        raise RuntimeError(f"no {prefix}_YYYYMMDD.zip in {url}")
    return url + names[-1]


def download(url: str, dest: Path) -> Path:
    if dest.exists() and dest.stat().st_size > 0:
        print(f"  have {dest}")
        return dest
    print(f"  get  {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=600) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    tmp.rename(dest)
    return dest


def unzip(path: Path) -> None:
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not (path.parent / name).exists():
                z.extract(name, path.parent)


def dem_tiles(bbox):
    """Copernicus tile names covering the bbox (tiles are 1x1 degree, named by SW corner)."""
    import math
    x0, y0, x1, y1 = bbox
    for lat in range(math.floor(y0), math.floor(y1) + 1):
        for lon in range(math.floor(x0), math.floor(x1) + 1):
            ns = f"N{lat:02d}" if lat >= 0 else f"S{-lat:02d}"
            ew = f"E{lon:03d}" if lon >= 0 else f"W{-lon:03d}"
            yield f"Copernicus_DSM_COG_10_{ns}_00_{ew}_00_DEM"


def main(cfg_path="config/pilot.yaml"):
    cfg = yaml.safe_load(open(cfg_path))
    code = cfg["town"]["ibge_code"]
    bbox = cfg["town"]["bbox"]
    sbbox = cfg["town"]["services_bbox"]
    rel = cfg["overture_release"]

    print("IBGE base map (BC25)")
    unzip(download(BC25_URL, RAW / "bc25_sc.zip"))
    print("IBGE address points (CNEFE 2022)")
    unzip(download(CNEFE_URL.format(code=code), RAW / f"cnefe_{code}.zip"))
    print("IBGE census tracts and household data")
    download(TRACTS_URL, RAW / "SC_setores_CD2022.gpkg")
    unzip(download(HOUSEHOLD2_URL, RAW / "domicilio2_BR.zip"))
    print("IBGE Census 2010 tracts and basic counts (development history)")
    unzip(download(C2010_MESH_URL, RAW / "c2010" / "sc_setores_2010.zip"))
    agg = RAW / "c2010" / "SC_agregados_2010.zip"
    if not agg.exists():
        download(latest_in_dir(C2010_AGG_DIR, "SC"), agg)
    with zipfile.ZipFile(agg) as z:
        name = next(n for n in z.namelist() if n.endswith("CSV/Basico_SC.csv"))
        target = RAW / "c2010" / "Basico_SC.csv"
        if not target.exists():
            target.write_bytes(z.read(name))
    print("Copernicus DEM")
    for n in dem_tiles(bbox):
        download(DEM_URL.format(n=n), RAW / f"{n}.tif")
    print("Overture Maps")
    overture.extract("buildings", "building", bbox, RAW / "buildings.parquet", rel)
    overture.extract("transportation", "segment", bbox, RAW / "roads.parquet", rel)
    overture.extract("places", "place", sbbox, RAW / "places.parquet", rel)
    overture.extract("divisions", "division", sbbox, RAW / "divisions.parquet", rel)  # neighbourhood names
    print("done")


if __name__ == "__main__":
    main(*sys.argv[1:])
