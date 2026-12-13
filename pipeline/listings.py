"""Collect property listings from local agency websites, politely, and keep a price history.

Usage:
  python -m pipeline.listings collect [--max-sites 80] [--max-pages 150] [--archive] [--only agencies,chavesnamao,caixa]
  python -m pipeline.listings import-caixa <Lista_imoveis_SC.csv>
  python -m pipeline.listings match

collect
  For each agency site in market/agency_sites.csv (nearest first):
  - reads robots.txt and skips the site if it does not allow this crawler, honouring Crawl-delay (min 2 s)
  - reads only the site's sitemaps (no free crawling), and keeps URLs that name the town
  - fetches each listing page and reads price, purpose (sale or rent), area, type, coordinates and neighbourhood
  - keeps listings in the pilot town and in the region towns (config `region.towns`), each tagged with its town,
    so the price analysis can compare against the city and the region median
  - appends every observation to market/listings/history.csv, so prices are tracked between runs
  - with --archive, also asks the Internet Archive (Wayback Machine) for the oldest saved copy of each
    listing and reads its price, to get a first-seen price
  Run it from a normal internet connection (your computer). Cloud sandboxes usually cannot reach agency sites.
  It needs only market/agency_sites.csv and market/neighbourhoods.json (kept in git), not the raw data.
  Besides agency sites it reads two sources that allow it (see market/source_policy.md):
  - Chaves na Mão through its agent search API (pipeline/sources/chavesnamao.py)
  - Caixa's public CSV of bank-owned properties (pipeline/sources/caixa.py)

import-caixa
  Reads a Caixa list you downloaded by hand (when the site shows a bot check to scripts).

match
  Places listings on the map: by their own coordinates when the page has them (then linked to the nearest
  building within 60 m), otherwise by neighbourhood name. Writes output/listings.geojson.
"""
import argparse
import csv
import datetime as dt
import gzip
import html
import json
import re
import time
import urllib.error
import urllib.parse as up
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

AGENT = "BrazilPlanListingBot/0.1 (personal property research; low volume)"
MARKET = Path("market")
HIST = MARKET / "listings" / "history.csv"
CURRENT = MARKET / "listings" / "current.json"
OUT = Path("output")
FIELDS = ["seen_at", "url", "source", "agency", "town", "status", "purpose", "type", "price_brl", "area_m2", "area_min_m2",
          "bedrooms", "lat", "lon", "neighbourhood", "title", "archived_at", "archived_price_brl", "appraisal_brl"]

LISTING_WORDS = ("imovel", "imoveis", "casa", "terreno", "lote", "venda", "aluguel", "locacao", "apartamento",
                 "sobrado", "chacara", "propriedade", "property", "detalhe", "anuncio")
RENT_WORDS = ("aluguel", "alugar", "locacao", "temporada", "/rent", "para-alugar")
GONE_WORDS = ("vendido", "indisponível", "indisponivel", "imóvel não encontrado", "imovel nao encontrado", "alugado")


def slug(text):
    import unicodedata
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


# ---------------------------------------------------------------- http
class Site:
    def __init__(self, host):
        self.host = host
        self.base = None
        self.delay = 2.0
        self.rp = None
        self.last = 0.0

    def get(self, url, timeout=25):
        wait = self.last + self.delay - time.time()
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept-Language": "pt-BR,pt;q=0.9"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(5_000_000)
            if r.headers.get("Content-Encoding") == "gzip" or url.endswith(".gz"):
                try:
                    data = gzip.decompress(data)
                except OSError:
                    pass
            return r.status, r.geturl(), data.decode(r.headers.get_content_charset() or "utf-8", "replace")

    def allowed(self, url):
        return self.rp is None or self.rp.can_fetch(AGENT, url)

    def open(self):
        """Find the base URL and read robots.txt. Returns False when the site cannot or may not be crawled."""
        for scheme in ("https://www.", "https://", "http://www."):
            base = scheme + self.host
            try:
                status, final, text = self.get(base + "/robots.txt", timeout=15)
            except urllib.error.HTTPError as e:
                if e.code in (404, 410):
                    self.base, self.rp = base, None  # no robots.txt: crawling is allowed by convention
                    return True
                if e.code in (401, 403):
                    return False
                continue
            except Exception:
                continue
            self.base = base
            self.rp = urllib.robotparser.RobotFileParser()
            self.rp.parse(text.splitlines())
            cd = self.rp.crawl_delay(AGENT)
            if cd:
                self.delay = max(self.delay, float(cd))
            self.sitemaps = self.rp.site_maps() or []
            return self.rp.can_fetch(AGENT, base + "/")
        return False


# ---------------------------------------------------------------- sitemaps
def sitemap_urls(site, town_slugs, limit_files=40, limit_urls=30000):
    queue = list(getattr(site, "sitemaps", []) or []) or [site.base + "/sitemap.xml", site.base + "/sitemap_index.xml"]
    seen, out, files = set(), [], 0
    while queue and files < limit_files and len(out) < limit_urls:
        sm = queue.pop(0)
        if sm in seen or not site.allowed(sm):
            continue
        seen.add(sm)
        try:
            _, _, text = site.get(sm)
            files += 1
            root = ET.fromstring(text.encode("utf-8", "replace"))
        except Exception:
            continue
        for loc in root.iter():
            if not loc.tag.endswith("loc") or not loc.text:
                continue
            u = loc.text.strip()
            if root.tag.endswith("sitemapindex"):
                queue.append(u)
            else:
                low = u.lower()
                if any(t in low for t in town_slugs) and any(w in low for w in LISTING_WORDS):
                    out.append(u)
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------- parsing
PRICE_RE = re.compile(r"R\$\s*([0-9]{1,3}(?:\.[0-9]{3})+|[0-9]{3,})(?:,[0-9]{2})?")
AREA_RE = re.compile(r"([0-9]{2,6}(?:[.,][0-9]{1,2})?)\s*(?:m²|m2|m&sup2;)", re.I)
BED_RE = re.compile(r"([0-9]{1,2})\s*(?:quartos?|dormit[óo]rios?|su[íi]tes?)", re.I)
COORD_RE = re.compile(r"(-2[6-9]\.[0-9]{4,})\s*[,;/ ]\s*(-4[8-9]\.[0-9]{4,})")
LATLNG_KEYS = re.compile(r"[\"']?(?:lat|latitude)[\"']?\s*[:=]\s*[\"']?(-2[6-9]\.[0-9]{4,}).{0,80}?[\"']?(?:lng|lon|longitude)[\"']?\s*[:=]\s*[\"']?(-4[8-9]\.[0-9]{4,})", re.I | re.S)


def _num(s):
    s = str(s).strip().replace("R$", "").strip()
    if re.fullmatch(r"[0-9.]+,[0-9]{1,2}", s):
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"[0-9]{1,3}(\.[0-9]{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def _jsonld(text):
    for m in re.finditer(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", text, re.S | re.I):
        try:
            data = json.loads(html.unescape(m.group(1).strip()))
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                yield d
                stack.extend(v for v in d.values() if isinstance(v, (dict, list)))
            elif isinstance(d, list):
                stack.extend(d)


def _meta(text, prop):
    m = re.search(r"<meta[^>]+(?:property|name)=[\"']" + re.escape(prop) + r"[\"'][^>]+content=[\"']([^\"']*)", text, re.I)
    return html.unescape(m.group(1)).strip() if m else None


def parse_listing(url, text, hoods):
    low_url = url.lower()
    title = _meta(text, "og:title") or (re.search(r"<title>(.*?)</title>", text, re.S | re.I) or [None, None])[1]
    title = html.unescape(re.sub(r"\s+", " ", title or "")).strip()[:200]
    desc = _meta(text, "og:description") or _meta(text, "description") or ""
    body = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
    plain = html.unescape(re.sub(r"<[^>]+>", " ", body))
    plain = re.sub(r"\s+", " ", plain)
    blob = (title + " " + desc + " " + plain[:20000]).lower()

    rec = {"title": title, "price_brl": None, "lat": None, "lon": None}
    for d in _jsonld(text):
        off = d.get("offers")
        offs = off if isinstance(off, list) else [off] if off else []
        for o in offs + [d]:
            if isinstance(o, dict) and o.get("price") and rec["price_brl"] is None:
                rec["price_brl"] = _num(o.get("price"))
        geo = d.get("geo")
        if isinstance(geo, dict) and geo.get("latitude"):
            rec["lat"], rec["lon"] = _num(geo["latitude"]), _num(geo["longitude"])
    purpose = "rent" if any(w in low_url or w in title.lower() for w in RENT_WORDS) else "sale"
    if rec["price_brl"] is None:
        prices = [p for p in (_num(m.group(1)) for m in PRICE_RE.finditer(title + " " + desc + " " + plain[:20000])) if p]
        if purpose == "sale":
            prices = [p for p in prices if 30_000 <= p <= 80_000_000]
            rec["price_brl"] = max(prices) if prices else None
        else:
            prices = [p for p in prices if 200 <= p <= 100_000]
            rec["price_brl"] = prices[0] if prices else None
    if rec["lat"] is None:
        m = LATLNG_KEYS.search(text) or COORD_RE.search(text)
        if m:
            rec["lat"], rec["lon"] = float(m.group(1)), float(m.group(2))
    areas = [a for a in (_num(m.group(1)) for m in AREA_RE.finditer(title + " " + desc + " " + plain[:20000])) if a and 15 <= a <= 200_000]
    rec["area_m2"] = max(areas) if areas else None  # the largest is usually the lot
    rec["area_min_m2"] = min(areas) if len(set(areas)) > 1 else None  # the smallest is usually the built area
    bed = BED_RE.search(blob)
    rec["bedrooms"] = int(bed.group(1)) if bed else None
    rec["purpose"] = purpose
    rec["type"] = next((t for t, words in [("land", ("terreno", "lote ")), ("house", ("casa", "sobrado", "chalé", "chale")),
                                            ("apartment", ("apartamento", "cobertura", "studio", "kitnet"))]
                        if any(w in low_url or w in title.lower() for w in words)), "other")
    rec["neighbourhood"] = next((h for h in hoods if h.lower() in blob), None)
    rec["status"] = "gone" if any(w in blob[:3000] for w in GONE_WORDS) else "listed"
    return rec


# ---------------------------------------------------------------- archive
def wayback_oldest(url):
    q = "https://web.archive.org/cdx/search/cdx?" + up.urlencode(
        {"url": url, "output": "json", "fl": "timestamp", "filter": "statuscode:200", "limit": "1"})
    try:
        req = urllib.request.Request(q, headers={"User-Agent": AGENT})
        rows = json.loads(urllib.request.urlopen(req, timeout=30).read() or b"[]")
        if len(rows) < 2:
            return None, None
        ts = rows[1][0]
        snap = f"https://web.archive.org/web/{ts}id_/{url}"
        text = urllib.request.urlopen(urllib.request.Request(snap, headers={"User-Agent": AGENT}), timeout=40).read().decode("utf-8", "replace")
        time.sleep(1.5)
        return dt.datetime.strptime(ts[:8], "%Y%m%d").date().isoformat(), parse_listing(url, text, [])["price_brl"]
    except Exception:
        return None, None


# ---------------------------------------------------------------- commands
def town_of(text, towns, default):
    """Which region town a listing is in, from its URL, title or text. `default` when only a neighbourhood matched."""
    low = slug(text)
    hits = [t for t in towns if slug(t) in low]
    return max(hits, key=len) if hits else default


def _open_history():
    import pandas as pd

    HIST.parent.mkdir(parents=True, exist_ok=True)
    if HIST.exists():  # older files lack the newer columns: rewrite them once with the full header
        with open(HIST) as fh:
            header = fh.readline().strip().split(",")
        if header != FIELDS:
            old = pd.read_csv(HIST, dtype=str)
            old.reindex(columns=FIELDS).to_csv(HIST, index=False)
    new_file = not HIST.exists()
    fh = open(HIST, "a", newline="")
    w = csv.DictWriter(fh, fieldnames=FIELDS)
    if new_file:
        w.writeheader()
    return fh, w


def collect(cfg, max_sites, max_pages, archive, only=None):
    import pandas as pd

    town = cfg["town"]["name"]
    region = cfg.get("region", {}).get("towns", [town])
    src_cfg = cfg.get("sources", {"agencies": True})
    use = {k for k, v in src_cfg.items() if v} if not only else set(only)
    town_slugs = {slug(town), slug(town).replace("governador", "gov"), slug(town).split("-", 1)[-1]}
    town_slugs |= {slug(t) for t in region}
    hoods_doc = json.loads((MARKET / "neighbourhoods.json").read_text())
    hoods = sorted(hoods_doc["hoods"], key=len, reverse=True)
    town_slugs |= {slug(h) for h in hoods if len(h) > 6}
    now = dt.datetime.now().isoformat(timespec="seconds")
    current = json.loads(CURRENT.read_text()) if CURRENT.exists() else {}
    report = []
    fh, w = _open_history()

    def record(u, rec):
        prev = current.get(u, {})
        if archive and "archived_at" not in prev and rec.get("status") == "listed" and rec.get("source") == "agency":
            rec["archived_at"], rec["archived_price_brl"] = wayback_oldest(u)
        else:
            rec["archived_at"], rec["archived_price_brl"] = prev.get("archived_at"), prev.get("archived_price_brl")
        rec["first_seen"] = prev.get("first_seen", now)
        rec.update({"seen_at": now, "url": u})
        w.writerow({k: rec.get(k) for k in FIELDS})
        current[u] = {**prev, **{k: v for k, v in rec.items() if v is not None}}

    if "chavesnamao" in use:
        from pipeline.sources import chavesnamao
        n = 0
        for rec in chavesnamao.collect(AGENT, region, "SC", {town: list(hoods)}):
            record(rec["url"], rec)
            n += 1
        report.append(("chavesnamao.com.br", f"{n} listings from the agent search API"))
    if "caixa" in use:
        from pipeline.sources import caixa
        recs = caixa.collect(AGENT, region)
        for rec in recs:
            record(rec["url"], rec)
        report.append(("venda-imoveis.caixa.gov.br", f"{len(recs)} bank-owned properties"))
    if "agencies" in use:
        sites = pd.read_csv(MARKET / "agency_sites.csv").head(max_sites)
        for _, s in sites.iterrows():
            site = Site(s["host"])
            if not site.open():
                report.append((s["host"], "skipped: robots.txt disallows or site unreachable"))
                continue
            urls = sitemap_urls(site, town_slugs)
            if not urls:
                report.append((s["host"], "no sitemap listings for the region"))
                continue
            n = 0
            for u in urls[:max_pages]:
                if not site.allowed(u):
                    continue
                try:
                    status, final, text = site.get(u)
                    rec = parse_listing(final, text, hoods)
                    rec["town"] = town_of(u + " " + rec.get("title", ""), region, town if rec.get("neighbourhood") else None) \
                        or town_of(text[:20000], region, town)
                except urllib.error.HTTPError as e:
                    rec = {"status": "gone" if e.code in (404, 410) else f"http {e.code}"}
                except Exception:
                    rec = {"status": "error"}
                rec.update({"agency": s["name"], "source": "agency"})
                record(u, rec)
                n += 1
            report.append((s["host"], f"{n} listing pages read"))
            print(f"{s['host']}: {n} listing pages")
    fh.close()
    CURRENT.write_text(json.dumps(current, ensure_ascii=False, indent=1))
    (MARKET / "listings" / "last_run.txt").write_text(f"run {now}\n" + "\n".join(f"{h}\t{r}" for h, r in report))
    print(f"{len(current)} listings known; report in market/listings/last_run.txt")


def import_caixa(cfg, path):
    from pipeline.sources import caixa

    region = cfg.get("region", {}).get("towns", [cfg["town"]["name"]])
    raw = Path(path).read_bytes()
    recs = caixa.parse(raw.decode("latin-1"), region)
    now = dt.datetime.now().isoformat(timespec="seconds")
    current = json.loads(CURRENT.read_text()) if CURRENT.exists() else {}
    fh, w = _open_history()
    for rec in recs:
        prev = current.get(rec["url"], {})
        rec.update({"seen_at": now, "first_seen": prev.get("first_seen", now)})
        w.writerow({k: rec.get(k) for k in FIELDS})
        current[rec["url"]] = {**prev, **{k: v for k, v in rec.items() if v is not None}}
    fh.close()
    CURRENT.parent.mkdir(parents=True, exist_ok=True)
    CURRENT.write_text(json.dumps(current, ensure_ascii=False, indent=1))
    print(f"imported {len(recs)} Caixa properties in the region")


def match_hood(name, hoods):
    """Map a portal's neighbourhood name to ours: exact, else one name contained in the other ("Armação")."""
    if not isinstance(name, str) or not name.strip():
        return None
    if name in hoods:
        return name
    s = slug(name)
    hits = [h for h in hoods if s and (s in slug(h) or slug(h) in s)]
    return hits[0] if len(hits) == 1 else None


def match(cfg):
    import geopandas as gpd
    import pandas as pd

    from pipeline.build_grid import METRIC, WGS

    if not CURRENT.exists():
        gpd.GeoDataFrame({"url": []}, geometry=[], crs=WGS).to_file(OUT / "listings.geojson", driver="GeoJSON")
        print("no listings collected yet; wrote an empty layer")
        return
    cur = pd.DataFrame(json.loads(CURRENT.read_text()).values())
    hist = pd.read_csv(HIST) if HIST.exists() else pd.DataFrame(columns=FIELDS)
    hoods = json.loads((MARKET / "neighbourhoods.json").read_text())
    grid = gpd.read_file(OUT / "grid.geojson").to_crs(METRIC)
    grid["hood"] = grid["h3"].map(hoods["hex_to_hood"])
    hood_pt = grid.dissolve("hood").centroid
    bld = gpd.read_file(OUT / "buildings.geojson").to_crs(METRIC)
    bld["bid"] = bld.index

    cur = cur[cur.get("status", "listed") == "listed"].copy()
    if "town" in cur:  # region listings feed the region median but are not drawn on the pilot town map
        cur = cur[cur["town"].isna() | (cur["town"] == cfg["town"]["name"])]
    for c in ["lat", "lon", "price_brl", "area_m2", "area_min_m2", "archived_price_brl", "appraisal_brl"]:
        cur[c] = pd.to_numeric(cur.get(c), errors="coerce")
    if "neighbourhood" not in cur:
        cur["neighbourhood"] = None
    cur["neighbourhood"] = cur["neighbourhood"].map(lambda n: match_hood(n, list(hood_pt.index)))
    # price history per URL
    hist["price_brl"] = pd.to_numeric(hist["price_brl"], errors="coerce")
    hp = hist.dropna(subset=["price_brl"]).groupby("url")["price_brl"].agg(["min", "max", "count"])
    cur = cur.join(hp, on="url")
    has_xy = cur["lat"].notna()
    a = gpd.GeoDataFrame(cur[has_xy], geometry=gpd.points_from_xy(cur.loc[has_xy, "lon"], cur.loc[has_xy, "lat"]), crs=WGS).to_crs(METRIC)
    a["placed"] = "exact"
    b = cur[~has_xy & cur["neighbourhood"].isin(hood_pt.index)].copy()
    b = gpd.GeoDataFrame(b, geometry=list(hood_pt.loc[b["neighbourhood"]].values), crs=METRIC)
    b["placed"] = "neighbourhood"
    allp = pd.concat([a, b])
    if len(a):
        nb = gpd.sjoin_nearest(a[["geometry"]], bld[["bid", "geometry"]], max_distance=60, distance_col="d")
        nb = nb[~nb.index.duplicated()]
        allp.loc[nb.index[nb.index.isin(allp.index)], "building_id"] = nb["bid"]
    j = gpd.sjoin(allp, grid[["h3", "geometry"]], predicate="within", how="left")
    j = j[~j.index.duplicated()]
    allp["h3"] = j["h3"]
    allp["hood"] = allp["neighbourhood"].fillna(allp["h3"].map(hoods["hex_to_hood"]))
    keep = ["url", "source", "agency", "town", "purpose", "type", "price_brl", "area_m2", "area_min_m2", "appraisal_brl", "bedrooms", "title", "placed", "h3", "hood",
            "building_id", "first_seen", "seen_at", "archived_at", "archived_price_brl", "min", "max", "count"]
    for k in keep:
        if k not in allp:
            allp[k] = None
    allp = allp.rename(columns={"min": "min_price_brl", "max": "max_price_brl", "count": "observations"})
    keep = [k if k not in ("min", "max", "count") else {"min": "min_price_brl", "max": "max_price_brl", "count": "observations"}[k] for k in keep]
    allp[keep + ["geometry"]].to_crs(WGS).to_file(OUT / "listings.geojson", driver="GeoJSON")
    print(f"{len(allp)} listings placed: {int((allp['placed'] == 'exact').sum())} by coordinates, "
          f"{int((allp['placed'] == 'neighbourhood').sum())} by neighbourhood; "
          f"{int(allp['building_id'].notna().sum())} linked to a building")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["collect", "match", "import-caixa"])
    ap.add_argument("file", nargs="?", help="for import-caixa: the CSV you downloaded")
    ap.add_argument("--only", help="comma-separated sources: agencies,chavesnamao,caixa")
    ap.add_argument("--config", default="config/pilot.yaml")
    ap.add_argument("--max-sites", type=int, default=80)
    ap.add_argument("--max-pages", type=int, default=150)
    ap.add_argument("--archive", action="store_true")
    a = ap.parse_args()
    cfg = yaml.safe_load(open(a.config))
    if a.command == "collect":
        collect(cfg, a.max_sites, a.max_pages, a.archive, a.only.split(",") if a.only else None)
    elif a.command == "import-caixa":
        import_caixa(cfg, a.file)
    else:
        match(cfg)


if __name__ == "__main__":
    main()
