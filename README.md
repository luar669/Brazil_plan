# Brazil plan: coastal property finder

Personal tool to find lots and houses worth inspecting on the low-density coast of Santa Catarina,
using Brazilian open data. Pilot town: **Governador Celso Ramos**, the whole coast including the southern shore on
the Baía Norte (Caieira do Norte, Praia do Antenor).

The site has three tabs:

- **Zones**: hexagons near the sea, scored 0 to 100 on elevation, open land, utilities, roads, services
  and low risk of densification. Double-click a hexagon for the detail view. **Filters** (open by default) change
  the search live: distance from the sea (up to 1,500 m), minimum and maximum elevation (up to 150 m) and the
  maximum built share. The defaults come from `hard_filters` in `config/pilot.yaml`; the slider limits from
  `grid.analysis_distance_m` and `grid.analysis_max_elevation_m`. Rerun `python -m pipeline.run setup` after
  changing the limits.
- **Prices**: asking price per m² of every listing, compared with the **city median** and the **region median** for
  the same type (land, house, apartment). A listing at least **1 standard deviation below** either median is
  flagged as a **purchase opportunity**.
- **Development**: areas and houses with **potential for future development**: empty or lightly built land, or
  small one-floor houses, near a paved road, in places where households grew between the 2010 and 2022 census.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python -m pipeline.run setup      # once: downloads about 1 GB of open data and builds the map layers
python -m pipeline.run prices     # collects prices from the sources that allow it (run it from your own computer)
python -m pipeline.run analysis   # price per m², flags, development potential, then rebuilds the site
```

Open `output/site/index.html` in a browser (no server needed). The full table of listings with their flags is
`output/valuation_listings.csv` (opens in Excel or Numbers).

## Publish on GitHub Pages

The site is a static page, so GitHub Pages can host it with the normal street and satellite maps.

```bash
python -m pipeline.run analysis
python -m pipeline.publish_pages      # copies output/site/ to docs/
git add docs && git commit -m "Update site" && git push
```

One-time setup on github.com: **Settings > Pages > Build and deployment**: Source "Deploy from a branch",
branch `main`, folder `/docs`. The address is then `https://luar669.github.io/brazil_plan/`.

- GitHub Pages on a **private** repository needs a paid plan (GitHub Pro or higher). On a free plan, Pages only
  works if the repository is public.
- **The Pages site is public** even when the repository is private: anyone with the address can see the map,
  the agencies and any prices you collected.
- Without internet tiles (offline, or in a page that blocks outside images) the site switches by itself to
  "Our map", a street map drawn from our own open data (`pipeline/basemap.py`).

## Run the price analysis

1. **Collect prices** (needs a normal internet connection, so run it on your computer, not in a cloud sandbox):
   ```bash
   python -m pipeline.run prices                 # all allowed sources, 80 agency sites
   python -m pipeline.run prices --max-sites 20  # quicker first run
   python -m pipeline.run prices --archive       # also look up older prices in the Internet Archive
   python -m pipeline.run prices --only chavesnamao,caixa
   ```
   Every run appends to `market/listings/history.csv`. Running it again every week or month builds the
   **price history** that turns on the trend flag. `market/listings/last_run.txt` says what each source returned.
2. **Analyse** (works offline, a few seconds): `python -m pipeline.run analysis`.
3. **Read the result**: the Prices tab, or `output/valuation_listings.csv`.
   - `price_m2`: asking price ÷ area. Land and houses use the lot area, apartments the built area.
   - `vs_city_median`, `z_city`: difference to the median of the same type in the pilot town, in % and in standard
     deviations. `vs_region_median`, `z_region`: the same for the whole region.
   - `opportunity`: `z_city` or `z_region` is −1 or lower. `opportunity_city` and `opportunity_region` say which.
   - `check_data`: price per m² more than 4 times off the median; usually a wrong price or area on the page.
   - `price_history`, `price_change`: we saw the price more than once (or found an archived copy), and how it moved.
   - `development_history`: the census covers the area in 2010 and 2022.
   - `potential_future`, `potential_reason`: buildable lot, small house on a large lot, or an area with development
     potential (see below).
4. **Change the rules** in `config/pilot.yaml`: `region.towns`, `valuation.opportunity_sd` (1 = one standard
   deviation), `valuation.min_sample` (no flag with fewer comparables), and the `development` thresholds.

### How the flags are worked out

```mermaid
flowchart TD
    L[Listing for sale] --> A{Price and area<br/>on the page?}
    A -- no --> X[No price per m²<br/>listed without flag]
    A -- yes --> P[Price per m² =<br/>price ÷ area]
    P --> G{At least 5 listings<br/>of the same type?}
    G -- no --> N[Shown, no flag:<br/>not enough comparables]
    G -- yes --> T{More than 4x off<br/>the median?}
    T -- yes --> C[Check data]
    T -- no --> Z["z = (price per m² − median) ÷ SD<br/>for the city and for the region"]
    Z --> O{z ≤ −1 for the city<br/>or the region?}
    O -- yes --> OPP[Purchase opportunity]
    O -- no --> OK[Market price]
    L --> D{Land? Small house<br/>on a large lot?<br/>In a potential area?}
    D -- yes --> FUT[Potential future property]
```

Development potential of an area (hexagon of about 1.5 ha):

```mermaid
flowchart LR
    B[Built share and<br/>building sizes] --> U{Empty, or small<br/>one-floor houses?}
    R[Nearest paved road] --> RD{Within 300 m?}
    H[Households 2010 vs 2022<br/>census tracts] --> GR{Growing at least as<br/>fast as the median area?}
    U & RD & GR --> POT[Potential future property]
    A[Addresses within 500 m] -. no census history .-> GR
```

## How it fits together

```mermaid
flowchart LR
    subgraph Open data
        IBGE[IBGE: base map,<br/>census 2010 and 2022,<br/>address points]
        COP[Copernicus<br/>elevation]
        OVT[Overture Maps:<br/>buildings, roads, places]
    end
    subgraph Prices
        AG[Agency websites<br/>sitemaps, robots.txt]
        CNM[Chaves na Mão<br/>agent search API]
        CX[Caixa bank-owned<br/>property list]
        WB[Internet Archive<br/>older prices]
        FZ[FipeZap reports<br/>benchmarks]
    end
    IBGE & COP & OVT --> SETUP[run setup<br/>grid, scores, buildings]
    AG & CNM & CX & WB --> PR[run prices<br/>market/listings/]
    SETUP --> AN[run analysis<br/>history, match, valuation]
    PR --> AN
    FZ --> AN
    AN --> SITE[output/site<br/>static web page]
    AN --> CSV[valuation_listings.csv]
```

| Step | Module | Reads | Writes |
| --- | --- | --- | --- |
| setup | `fetch`, `build_grid`, `make_map`, `build_detail`, `market` | open data | `data/raw/`, `output/grid.geojson`, buildings, services, agencies, `market/neighbourhoods.json` |
| prices | `listings collect` (+ `sources/chavesnamao`, `sources/caixa`) | `market/agency_sites.csv` | `market/listings/history.csv`, `current.json`, `last_run.txt` |
| analysis | `history` | census 2010 and 2022 | `output/history.csv` |
| | `listings match` | listings, grid, buildings | `output/listings.geojson` |
| | `valuation` | all of the above, `market/benchmarks.yaml` | `output/valuation.json`, `valuation_listings.csv`, `potential.csv` |
| | `build_site` | `web/`, outputs | `output/site/` |

### Data model

```mermaid
classDiagram
    class Hexagon {
        h3 id
        score 0-100
        dist_sea_m, elevation_m, built_share
        land_use: empty / under-built / built
        hh_2010, hh_2022, hh_growth
        development_history: bool
        potential_future: bool
    }
    class Building {
        area_m2, floors
        open_around
        candidate: bool
        redevelop: bool
    }
    class Listing {
        url, source, agency, town
        type: land / house / apartment
        price_brl, area_m2, area_min_m2
        price_m2
        z_city, z_region
        opportunity: bool
        price_history: bool
        potential_future: bool
    }
    class PriceObservation {
        seen_at, url
        price_brl
    }
    class MarketStats {
        scope: city / region
        type
        n, median, sd
        trend
    }
    Hexagon "1" o-- "*" Building : contains
    Hexagon "1" o-- "*" Listing : located in
    Building "1" o-- "0..*" Listing : linked within 60 m
    Listing "1" *-- "*" PriceObservation : history.csv
    MarketStats ..> Listing : compared with
```

## Price sources and the rules we follow

Details per source in [`market/source_policy.md`](market/source_policy.md). In short:

- **Used**: local agency websites (sitemaps only, robots.txt respected, 2 s between requests), Chaves na Mão
  through the search API it offers to agents, Caixa's public list of bank-owned properties, and the Internet
  Archive for older prices.
- **Not used**: ZAP, VivaReal and OLX forbid automated collection in their terms. Imovelweb, Loft and Casa Mineira
  are not collected until their terms are confirmed (Loft's terms forbid scraping). The site links to their
  searches instead.
- If a source shows a bot check or stops allowing access, the collector skips it and says so in `last_run.txt`.

## Data sources (map)

| Filter | Source | Level |
| --- | --- | --- |
| Coastline, town limits | IBGE BC25 1:25,000 base map (2020) | approximate polygons |
| Elevation | Copernicus DEM 30 m (surface model, includes trees and roofs) | 30 m pixel |
| Buildings, open land | Overture Maps buildings (Google Open Buildings, Microsoft, OSM) | footprint |
| Density | IBGE CNEFE 2022 address points, large building footprints | point |
| Development history | IBGE Census 2010 and 2022 households per census tract | census tract |
| Water and sewage | IBGE Census 2022, household characteristics by census tract | census tract |
| Electricity | proxy: distance to existing buildings (ANEEL grid data not yet loaded) | footprint |
| Roads and paving | Overture Maps transportation (from OSM) | segment |
| Hospitals, shops, restaurants | Overture Maps places | point |
| Market benchmark | FipeZap residential sale index (apartments, big cities only) | city |
| Crime | not in the score yet: SSP-SC publishes it per town only | town |

## Known limits

- Asking prices, not sale prices. Agencies often round up; a flag means "worth a look", not "underpriced".
- Area on listing pages is not always clear (lot or built). Land and houses use the largest area on the page,
  apartments the smallest. Wrong areas show up as "check data".
- Construction year is not open data here, so "old" cannot be measured directly; the census growth of the area
  is the proxy. The town's property register (LAI request) would give the year per house.
- Census tracts are larger than hexagons, so household growth is the trend of the surrounding area.
- The 50% unbuilt rule is applied per hexagon, not per lot; lot boundaries need the town's property register.
- The BC25 coastline is approximate; OSM coastline would be sharper.
- Copernicus is a surface model, so tree cover adds a few metres of elevation.
- Water network share is 100% in every tract here, so that sub-score does not separate areas in this town.
