# Brazil plan: coastal property finder

Personal tool to find lots and houses worth inspecting on the low-density coast of Santa Catarina,
using Brazilian open data. Pilot town: **Governador Celso Ramos**.

## What it does now (step 2)

1. Downloads open data for the pilot town (`pipeline/fetch.py`).
2. Covers the land within 500 m of the sea with H3 hexagons (about 15,000 m² each).
3. Applies hard filters: within 500 m of the sea, 0 to 50 m elevation, at most 50% built.
4. Scores each remaining hexagon 0 to 100 from weighted sub-scores (`pipeline/build_grid.py`).
5. Writes a single-file interactive map with weight sliders (`pipeline/make_map.py`).

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pipeline.fetch        # about 1 GB of downloads, cached in data/raw/
python -m pipeline.build_grid   # writes output/grid.geojson
python -m pipeline.make_map     # writes output/zoning_map.html
```

Open `output/zoning_map.html` in a browser. Click a hexagon for its numbers, Street View and Google Maps links.
Change the weights in `config/pilot.yaml`, or live with the sliders on the map.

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
