"""Chaves na Mão: listings through the site's own agent search API, not by crawling its pages.

Why this source is allowed (checked 2026-12-13, re-checked on every run):
- robots.txt sets `Content-Signal: search=yes, ai-input=yes, ai-train=no` and allows `/.well-known/` and `/api/mcp`
  while it disallows the rest of `/api/` and query-string pages.
- https://www.chavesnamao.com.br/llms.txt asks agents to use `GET /.well-known/search?q=...` or the MCP server at
  `/api/mcp/` instead of crawling. We use the MCP tool `search_realty_listings` and fall back to the search URL.
- We only read listings for a personal price analysis (ai-input), never to train a model (ai-train=no).

Each call returns 15 listings; we ask with structured filters (city, state, property type) and page through the
results (at most 20 pages), with a pause of at least 2 seconds between calls.
"""
import json
import re
import time
import urllib.parse as up
import urllib.request
import urllib.robotparser

BASE = "https://www.chavesnamao.com.br"
MCP = BASE + "/api/mcp/"
SEARCH = BASE + "/.well-known/search?q="
TYPES = {"land": "terreno", "house": "casa", "apartment": "apartamento"}
DELAY = 2.0


class Client:
    def __init__(self, agent):
        self.agent = agent
        self.session = None
        self.last = 0.0
        self.mcp_ok = True
        self.rid = 0

    def _wait(self):
        w = self.last + DELAY - time.time()
        if w > 0:
            time.sleep(w)
        self.last = time.time()

    def allowed(self):
        rp = urllib.robotparser.RobotFileParser()
        req = urllib.request.Request(BASE + "/robots.txt", headers={"User-Agent": self.agent})
        text = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
        rp.parse(text.splitlines())
        signal_ok = "ai-input=no" not in text.replace(" ", "").lower()
        return signal_ok, rp.can_fetch(self.agent, MCP), rp.can_fetch(self.agent, SEARCH + "x")

    # ---------------------------------------------------------------- MCP over streamable HTTP
    def _rpc(self, method, params=None, notify=False):
        self._wait()
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.rid += 1
            body["id"] = self.rid
        headers = {"User-Agent": self.agent, "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        req = urllib.request.Request(MCP, data=json.dumps(body).encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=40) as r:
            self.session = r.headers.get("Mcp-Session-Id") or self.session
            raw = r.read().decode("utf-8", "replace")
        if notify or not raw.strip():
            return None
        if raw.lstrip().startswith("{"):
            msg = json.loads(raw)
        else:  # server-sent events: take the last data line that holds our answer
            msg = None
            for line in raw.splitlines():
                if line.startswith("data:"):
                    try:
                        m = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if m.get("id") == body.get("id"):
                        msg = m
        if msg is None:
            raise RuntimeError("no MCP answer")
        if "error" in msg:
            raise RuntimeError(msg["error"])
        return msg.get("result")

    def start(self):
        self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "brazil-plan-price-check", "version": "0.2"}})
        self._rpc("notifications/initialized", notify=True)
        tools = self._rpc("tools/list") or {}
        names = [t.get("name") for t in tools.get("tools", [])]
        if "search_realty_listings" not in names:
            raise RuntimeError(f"search_realty_listings not offered (tools: {names})")

    def search(self, query, filters=None, page=1):
        """Returns (records, pagination). Tries MCP (structured filters) first, then the plain search URL."""
        if self.mcp_ok:
            try:
                if self.session is None:
                    self.start()
                args = {"query": query, "page": page}
                if filters:
                    args["filters"] = filters
                res = self._rpc("tools/call", {"name": "search_realty_listings", "arguments": args}) or {}
                sc = res.get("structuredContent") or {}
                if sc.get("isError"):
                    raise LookupError(sc.get("message") or "search refused")
                recs = from_structured(sc)
                text = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
                if not recs:
                    recs = from_text(text)
                return recs, sc.get("pagination") or {}
            except LookupError:
                raise
            except Exception as e:  # MCP not usable from here: fall back for the rest of the run
                print(f"  chavesnamao MCP unavailable ({e}); using the search URL")
                self.mcp_ok = False
        if page > 1:
            return [], {}
        self._wait()
        req = urllib.request.Request(SEARCH + up.quote(query), headers={"User-Agent": self.agent, "Accept": "text/markdown, text/plain"})
        text = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
        return from_text(text), {}


# ---------------------------------------------------------------- parsing
def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^0-9,.]", "", str(v))
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"[0-9]{1,3}(\.[0-9]{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def _pick(d, *keys):
    for k in keys:
        for kk in d:
            if kk.lower() == k:
                return d[kk]
    return None


def from_structured(data):
    """Read listings from MCP structuredContent, whatever the list is called."""
    if not data:
        return []
    if isinstance(data, list):
        items = data
    else:
        items = data.get("results") if isinstance(data.get("results"), list) else \
            next((v for v in data.values() if isinstance(v, list)), [])
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        loc = _pick(it, "location", "localizacao", "address", "endereco") or {}
        loc_text = json.dumps(loc, ensure_ascii=False) if isinstance(loc, dict) else str(loc)
        out.append({
            "url": _pick(it, "url", "link"),
            "title": _pick(it, "title", "titulo") or "",
            "price_brl": _num(_pick(it, "pricebrl", "price", "preco", "valor")),
            "area_m2": _num(_pick(it, "aream2", "area", "totalarea", "area_total", "usefularea", "area_util")),
            "bedrooms": _num(_pick(it, "bedrooms", "quartos", "dormitorios")),
            "location": loc_text,
            "neighbourhood": (loc.get("neighborhood") or loc.get("bairro")) if isinstance(loc, dict) else None,
            "city": (loc.get("city") or loc.get("cidade")) if isinstance(loc, dict) else None,
            "state": (loc.get("state") or loc.get("uf")) if isinstance(loc, dict) else None,
            "property_type": _pick(it, "propertytype", "tipo"),
            "lat": _num(_pick(it, "lat", "latitude")),
            "lon": _num(_pick(it, "lng", "lon", "longitude")),
        })
    return [r for r in out if r["url"]]


URL_RE = re.compile(r"https?://(?:www\.)?chavesnamao\.com\.br/[^\s)\]>\"']+")
PRICE_RE = re.compile(r"R\$\s*([0-9][0-9.]*(?:,[0-9]{2})?)")
AREA_RE = re.compile(r"([0-9][0-9.]*(?:,[0-9]+)?)\s*m(?:²|2)\b", re.I)
BED_RE = re.compile(r"([0-9]{1,2})\s*(?:quartos?|dormit)", re.I)


def from_text(text):
    """Read listings from the Markdown answer: one block per listing URL."""
    out = []
    blocks = re.split(r"\n(?=\s*(?:#{1,4} |\d+[.)] |[-*] ))", text or "")
    for b in blocks:
        m = URL_RE.search(b)
        if not m:
            continue
        price = PRICE_RE.search(b)
        areas = [_num(a) for a in AREA_RE.findall(b)]
        areas = [a for a in areas if a and 10 <= a <= 500_000]
        bed = BED_RE.search(b)
        title = re.sub(r"[#*\[\]]", "", b.strip().splitlines()[0])[:200].strip()
        out.append({"url": m.group(0).rstrip(".,"), "title": title,
                    "price_brl": _num(price.group(1)) if price else None,
                    "area_m2": max(areas) if areas else None,
                    "area_min_m2": min(areas) if len(areas) > 1 else None,
                    "bedrooms": _num(bed.group(1)) if bed else None, "location": b[:400]})
    return list({r["url"]: r for r in out}.values())


def _norm(t):
    import unicodedata
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower().strip()


MAX_PAGES = 20  # the API serves at most 20 pages of 15


def collect(agent, towns, uf, hoods_by_town):
    """Yield listing records for every town and property type, page by page, using the API's structured filters.

    A town/type with more than MAX_PAGES pages is also searched by neighbourhood (where we know them) so the
    cap does not hide listings. Results whose city is not the town asked for are dropped (the API can match
    another state's city of the same name, e.g. Palmas/TO for the beach of Palmas).
    """
    c = Client(agent)
    try:
        signal_ok, mcp_ok, search_ok = c.allowed()
    except Exception as e:
        print(f"  chavesnamao: robots.txt unreachable ({e}); skipped")
        return
    if not signal_ok or not (mcp_ok or search_ok):
        print("  chavesnamao: robots.txt no longer allows agent searches; skipped")
        return
    c.mcp_ok = mcp_ok
    seen = set()

    def run(town, typ, word, hood=None):
        filters = {"transaction": "venda", "propertyType": word, "city": town, "state": uf}
        if hood:
            filters["neighborhood"] = hood
        q = f"{word} à venda em {hood + ', ' if hood else ''}{town} {uf}"
        page, pages, kept, dropped = 1, 1, 0, 0
        while page <= min(pages, MAX_PAGES):
            try:
                recs, pg = c.search(q, filters, page)
            except LookupError as e:
                print(f"  chavesnamao: '{q}' refused ({e})")
                break
            except Exception as e:
                print(f"  chavesnamao: '{q}' p{page} failed ({e})")
                break
            pages = int(pg.get("totalPages") or 1)
            for r in recs:
                if r.get("city") and (_norm(r["city"]) != _norm(town) or (r.get("state") or uf).upper() != uf):
                    dropped += 1
                    continue
                if r["url"] in seen:
                    continue
                seen.add(r["url"])
                r.update({"source": "chavesnamao", "agency": "Chaves na Mão", "town": town, "type": typ,
                          "purpose": "sale", "status": "listed"})
                if hood and not r.get("neighbourhood"):
                    r["neighbourhood"] = hood
                kept += 1
                yield r
            if not recs:
                break
            page += 1
        print(f"  chavesnamao: {q}: {kept} kept, {dropped} other-city dropped, {pages} page(s)")
        return pages

    for town in towns:
        for typ, word in TYPES.items():
            gen = run(town, typ, word)
            pages = yield from gen
            if pages and pages > MAX_PAGES:
                for hood in hoods_by_town.get(town, []):
                    yield from run(town, typ, word, hood)
