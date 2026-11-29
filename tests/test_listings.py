from pipeline.listings import parse_listing, _num

PAGE = """<html><head><title>Casa 3 quartos à venda em Palmas - Governador Celso Ramos</title>
<meta property="og:description" content="Casa com 3 quartos, 140 m² construídos em terreno de 450 m²">
<script type="application/ld+json">{"@type":"Product","name":"Casa","offers":{"@type":"Offer","price":"890000.00","priceCurrency":"BRL"}}</script>
</head><body><p>Valor R$ 890.000,00</p><div data-x='{"lat": -27.3301234, "lng": -48.5401234}'></div></body></html>"""

RENT = """<html><head><title>Casa para alugar - Ganchos do Meio</title></head>
<body>Aluguel R$ 2.500,00 por mês, IPTU R$ 120,00. 2 dormitórios, 80 m2.</body></html>"""


def test_num():
    assert _num("890.000,00") == 890000.0
    assert _num("1.250.000") == 1250000.0
    assert _num("2500") == 2500.0


def test_sale_page():
    r = parse_listing("https://ex.com/imovel/casa-venda-palmas-governador-celso-ramos/123", PAGE, ["Palmas", "Ganchos do Meio"])
    assert r["price_brl"] == 890000.0
    assert r["purpose"] == "sale" and r["type"] == "house"
    assert r["area_m2"] == 450.0 and r["bedrooms"] == 3
    assert abs(r["lat"] + 27.3301234) < 1e-6 and abs(r["lon"] + 48.5401234) < 1e-6
    assert r["neighbourhood"] == "Palmas" and r["status"] == "listed"


def test_rent_page():
    r = parse_listing("https://ex.com/aluguel/casa/987", RENT, ["Ganchos do Meio"])
    assert r["purpose"] == "rent" and r["price_brl"] == 2500.0
    assert r["bedrooms"] == 2 and r["area_m2"] == 80.0
    assert r["lat"] is None and r["neighbourhood"] == "Ganchos do Meio"


def test_sitemap_prefers_local_files():
    from pipeline.listings import sitemap_urls

    index = """<sitemapindex><sitemap><loc>https://agg.com/sm/rio-de-janeiro.xml</loc></sitemap>
    <sitemap><loc>https://agg.com/sm/santa-catarina.xml</loc></sitemap></sitemapindex>"""
    sc = """<urlset><url><loc>https://agg.com/imovel/casa-palmas-governador-celso-ramos-1</loc></url>
    <url><loc>https://agg.com/imovel/casa-centro-florianopolis-2</loc></url></urlset>"""
    pages = {"https://agg.com/sitemap.xml": index, "https://agg.com/sm/santa-catarina.xml": sc,
             "https://agg.com/sm/rio-de-janeiro.xml": "<urlset></urlset>"}
    read = []

    class FakeSite:
        base = "https://agg.com"
        sitemaps = ["https://agg.com/sitemap.xml"]

        def allowed(self, url):
            return True

        def get(self, url):
            read.append(url)
            return 200, url, pages[url]

    urls = sitemap_urls(FakeSite(), {"governador-celso-ramos"}, limit_files=2, prefer=("santa-catarina",))
    assert urls == ["https://agg.com/imovel/casa-palmas-governador-celso-ramos-1"]
    assert read == ["https://agg.com/sitemap.xml", "https://agg.com/sm/santa-catarina.xml"]
