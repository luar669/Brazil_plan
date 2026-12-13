"""Caixa Econômica Federal: the bank's public list of its own properties for sale in Santa Catarina.

Caixa offers this list as a CSV download ("Baixar lista de imóveis") on its property sales site, one file per
state. We download that single file once per run, only if robots.txt allows it. If the site answers with a
bot check or a block page instead of the CSV, we stop and report it; we do not try to get around it.
Bank-owned properties are often sold below market, so they are useful comparables and possible buys.
"""
import csv
import io
import re
import unicodedata
import urllib.request
import urllib.robotparser

BASE = "https://venda-imoveis.caixa.gov.br"
LIST = BASE + "/listaweb/Lista_imoveis_{uf}.csv"


def _slug(t):
    t = unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _num(s):
    s = str(s or "").strip()
    if not s:
        return None
    s = re.sub(r"[^0-9,.]", "", s)
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


AREA_RE = {
    "lot": re.compile(r"([0-9.,]+)\s*de\s*[áa]rea\s*do\s*terreno", re.I),
    "private": re.compile(r"([0-9.,]+)\s*de\s*[áa]rea\s*privativa", re.I),
    "total": re.compile(r"([0-9.,]+)\s*de\s*[áa]rea\s*total", re.I),
}


def parse(text, towns):
    """Rows of the CSV for the given towns, as listing records."""
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if "Cidade" in l and "Pre" in l), None)
    if start is None:
        raise RuntimeError("the file does not look like Caixa's property list")
    rows = csv.DictReader(io.StringIO("\n".join(lines[start:])), delimiter=";")
    wanted = {_slug(t): t for t in towns}
    out = []
    for r in rows:
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
        town = wanted.get(_slug(r.get("Cidade", "")))
        if not town:
            continue
        desc = r.get("Descrição") or r.get("Descricao") or ""
        areas = {k: _num(m.group(1)) if (m := rx.search(desc)) else None for k, rx in AREA_RE.items()}
        kind = desc.split(",")[0].strip().lower()
        typ = "land" if "terreno" in kind or "lote" in kind else "apartment" if "apartamento" in kind else "house" if ("casa" in kind or "sobrado" in kind) else "other"
        lot = areas["lot"] if areas["lot"] else None
        built = areas["private"] or areas["total"] or None
        area = lot if typ in ("land", "house") and lot else built
        price_key = next((k for k in r if k.startswith("Pre")), None)
        val_key = next((k for k in r if k.lower().startswith("valor de avalia")), None)
        link = next((v for k, v in r.items() if k.lower().startswith("link")), "")
        out.append({
            "url": link or f"{BASE}/#imovel-{r.get(next(iter(r)), '')}",
            "title": f"{desc[:120]} - {r.get('Endereço') or r.get('Endereco') or ''}".strip(" -"),
            "price_brl": _num(r.get(price_key)) if price_key else None,
            "appraisal_brl": _num(r.get(val_key)) if val_key else None,
            "area_m2": area, "area_min_m2": built if area != built else None,
            "neighbourhood": r.get("Bairro") or None, "town": town, "type": typ,
            "purpose": "sale", "status": "listed", "source": "caixa", "agency": "Caixa (bank-owned)",
            "sale_mode": next((v for k, v in r.items() if k.lower().startswith("modalidade")), None),
        })
    return out


def collect(agent, towns, uf="SC"):
    rp = urllib.robotparser.RobotFileParser()
    url = LIST.format(uf=uf)
    try:
        req = urllib.request.Request(BASE + "/robots.txt", headers={"User-Agent": agent})
        with urllib.request.urlopen(req, timeout=20) as r:
            rp.parse(r.read().decode("utf-8", "replace").splitlines())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            print("  caixa: robots.txt refused; skipped")
            return []
        rp = None  # no robots.txt: allowed by convention
    except Exception as e:
        print(f"  caixa: site unreachable ({e}); skipped")
        return []
    if rp is not None and not rp.can_fetch(agent, url):
        print("  caixa: robots.txt disallows the list; skipped")
        return []
    try:
        req = urllib.request.Request(url, headers={"User-Agent": agent})
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
    except Exception as e:
        print(f"  caixa: download refused ({e}); skipped. Download it by hand from {BASE} and run "
              f"`python -m pipeline.listings import-caixa <file>`")
        return []
    text = raw.decode("latin-1")
    if "<html" in text[:500].lower():
        print("  caixa: got a web page (probably a bot check) instead of the CSV; skipped, not bypassed. "
              f"Download it by hand from {BASE} and run `python -m pipeline.listings import-caixa <file>`")
        return []
    recs = parse(text, towns)
    print(f"  caixa: {len(recs)} properties in the region")
    return recs
