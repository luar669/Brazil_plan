# Brazil plan: coastal property finder

Personal tool to find lots and houses worth inspecting on the low-density coast of Santa Catarina,
using Brazilian open data. Pilot town: **Governador Celso Ramos**.

## What it does now (steps 2 and 3)

1. Downloads open data for the pilot town (`pipeline/fetch.py`).
2. Covers the land within 500 m of the sea with H3 hexagons (about 15,000 m² each).
3. Applies hard filters: within 500 m of the sea, 1 to 50 m elevation (0 m is water in the elevation model), at most 50% built.
4. Scores each remaining hexagon 0 to 100 from weighted sub-scores (`pipeline/build_grid.py`).
5. Writes a single-file interactive map with weight sliders (`pipeline/make_map.py`).
6. Builds lot-level layers: building footprints with candidate houses, an open-land heatmap and named services (`pipeline/build_detail.py`).
7. Assembles a static website with the zoning map and a zone detail view (`pipeline/build_site.py`, source in `web/`).

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pipeline.fetch        # about 1 GB of downloads, cached in data/raw/
python -m pipeline.build_grid   # writes output/grid.geojson
python -m pipeline.make_map     # writes output/zoning_map.html
python -m pipeline.build_detail # writes buildings, open land and services layers
python -m pipeline.market       # agencies, neighbourhoods and portal links (market/)
python -m pipeline.listings collect --archive   # run from your own computer, see below
python -m pipeline.listings match
python -m pipeline.build_site   # writes output/site/
```

Open `output/site/index.html` in a browser (no server needed). Double-click a hexagon, or pick one of the
top zones, to open the detail view: candidate houses in orange, a heatmap of open elevated land, nearby services,
and a side panel with the zone's numbers. Click a building for its footprint, floors and Street View link.

A candidate house is up to 2 floors, 40 to 400 m² of footprint, with at least 80% of a 30 m ring around it open.
Change the weights in `config/pilot.yaml`, or live with the sliders on the map.

## Prices and availability

The detail view lists, for each zone, the properties for sale or rent found on local agency websites. It also shows
search links to the big portals (ZAP, VivaReal, Casa Mineira, OLX, Imovelweb, Caixa auctions) for the zone's
neighbourhood, and the nearest agencies with their website and WhatsApp.

`pipeline.listings collect` reads local agency sites (about 2,150 with their own website within 60 km, nearest
first, 250 per run by default) and four listing aggregators whose robots.txt allows generic crawlers (Loft, Casa
Mineira, Chaves na Mão, Imovelweb; see `market.aggregators` in the config). It reads only sites whose robots.txt allows it, only through their sitemaps, and
waits at least 2 seconds between requests. It does not touch the big portals, whose terms forbid automated
collection. Every run appends to `market/listings/history.csv`, so price changes and withdrawn listings show up over
time. With `--archive` it also reads the oldest copy of each listing saved by the Internet Archive, to get an earlier
price. Listings with coordinates are tied to the nearest building within 60 m. The others are placed by
neighbourhood name.

## Data sources

| Filter | Source | Level |
| --- | --- | --- |
| Coastline, town limits | IBGE BC25 1:25,000 base map (2020) | approximate polygons |
| Elevation | Copernicus DEM 30 m (surface model, includes trees and roofs) | 30 m pixel |
| Buildings, open land | Overture Maps buildings (Google Open Buildings, Microsoft, OSM) | footprint |
| Density | IBGE CNEFE 2022 address points, large building footprints | point |
| Water and sewage | IBGE Census 2022, household characteristics by census tract | census tract |
| Electricity | proxy: distance to existing buildings (ANEEL grid data not yet loaded) | footprint |
| Roads and paving | Overture Maps transportation (from OSM) | segment |
| Hospitals, shops, restaurants | Overture Maps places | point |
| Crime | not in the score yet: SSP-SC publishes it per town only | town |

## Known limits

- The 50% unbuilt rule is applied per hexagon, not per lot; lot boundaries need the town's property register.
- The BC25 coastline is approximate; OSM coastline would be sharper.
- Copernicus is a surface model, so tree cover adds a few metres of elevation.
- Water network share is 100% in every tract here, so that sub-score does not separate areas in this town.
