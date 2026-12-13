# Price sources: what we may collect, and how

Checked on 2026-12-13. The collector re-reads robots.txt on every run and skips a source that no longer allows it.
A source that blocks automated access is reported and skipped; it is never worked around.

| Source | Used? | Why | How |
| --- | --- | --- | --- |
| Local agency websites (`market/agency_sites.csv`) | Yes | Small sites; robots.txt is the published rule | Sitemaps only, robots.txt per site, at least 2 s between requests, own user agent |
| Chaves na Mão | Yes | robots.txt `Content-Signal: search=yes, ai-input=yes, ai-train=no`; `/.well-known/` and `/api/mcp` allowed; its `llms.txt` asks agents to use its search API instead of crawling | Its MCP tool `search_realty_listings`, fallback `/.well-known/search?q=`; 15 results per query, 2 s apart |
| Caixa (bank-owned properties) | Yes, if the download works | Caixa publishes the state list as a CSV download for the public | One file per run, robots.txt checked. If the site shows a bot check, the run skips it; download the file by hand and use `python -m pipeline.listings import-caixa <file>` |
| Internet Archive (older copies of listings) | Optional (`--archive`) | Public API meant for this | Oldest saved copy of each agency listing, 1.5 s apart |
| FipeZap index | As a benchmark only | Published monthly reports | Numbers typed into `market/benchmarks.yaml` with the report link; not scraped |
| ZAP Imóveis, VivaReal, OLX | No | Terms of use forbid automated collection | Search links in the site only |
| Imovelweb, Loft, Casa Mineira | No (for now) | robots.txt allows generic crawlers, but the terms were not confirmed; Loft's terms forbid scraping its content | Search links only. Add to the collector only after reading their terms |
| Trovit, Mitula, Nestoria | No | Disallow listing pages in robots.txt or publish no sitemap | None |

Everything collected is for a personal investment analysis. Nothing is republished and nothing is used to train a model.
