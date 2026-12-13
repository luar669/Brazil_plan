"""One command per job, so you do not have to remember the order of the steps.

  python -m pipeline.run setup      download open data and build the map layers (once, about 1 GB, 10-20 min)
  python -m pipeline.run prices     collect prices from the allowed sources (run from your own computer)
  python -m pipeline.run analysis   price per m², opportunity and development flags, then rebuild the site
  python -m pipeline.run all        setup + prices + analysis

Options: --config config/pilot.yaml, --max-sites N (agency sites per price run), --archive (look up older prices
in the Internet Archive), --only agencies,chavesnamao,caixa (limit the price sources).
"""
import argparse
import time

import yaml

from pipeline import basemap, build_detail, build_grid, build_site, fetch, history, listings, make_map, market, valuation


def step(name, fn, *a):
    t = time.time()
    print(f"\n== {name}")
    fn(*a)
    print(f"   ({time.time() - t:.0f}s)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job", choices=["setup", "prices", "analysis", "all"])
    ap.add_argument("--config", default="config/pilot.yaml")
    ap.add_argument("--max-sites", type=int, default=80)
    ap.add_argument("--max-pages", type=int, default=150)
    ap.add_argument("--archive", action="store_true")
    ap.add_argument("--only")
    a = ap.parse_args()
    cfg = yaml.safe_load(open(a.config))
    if a.job in ("setup", "all"):
        step("download open data", fetch.main, a.config)
        step("hexagon grid and scores", build_grid.main, a.config)
        step("zoning map (single file)", make_map.main, a.config)
        step("buildings, open land, services", build_detail.main, a.config)
        step("agencies and neighbourhoods", market.main, a.config)
        step("own street map (for when map tiles cannot load)", basemap.main, a.config)
    if a.job in ("prices", "all"):
        step("collect prices", listings.collect, cfg, a.max_sites, a.max_pages, a.archive,
             a.only.split(",") if a.only else None)
    if a.job in ("analysis", "prices", "all"):
        step("development history (census 2010 vs 2022)", history.main, a.config)
        step("place listings on the map", listings.match, cfg)
        step("price per m², opportunities, development potential", valuation.main, a.config)
        step("website", build_site.main, a.config)
        print("\nOpen output/site/index.html in a browser. The full table is output/valuation_listings.csv.")


if __name__ == "__main__":
    main()
