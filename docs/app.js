/* Coastal property finder: zoning map + zone detail view. Data comes from data/*.js (window.DATA). */
(function () {
  const D = window.DATA;
  const cfg = D.config;
  const weights = Object.assign({}, cfg.weights);
  const LABELS = cfg.labels;
  const ZONE_RADIUS_M = 260; // a zone = the clicked hexagon and the two rings around it

  // ---------- helpers ----------
  const $ = (id) => document.getElementById(id);
  const pct = (v) => (v == null || Number.isNaN(v) ? 'n/a' : (v > 0 ? '+' : '') + Math.round(v * 100) + '%');
  const fmt = (v, d = 0) => (v == null || Number.isNaN(v) ? 'n/a' : Number(v).toFixed(d));
  function km(a, b) { // haversine, [lng, lat]
    const R = 6371, r = Math.PI / 180;
    const dLat = (b[1] - a[1]) * r, dLng = (b[0] - a[0]) * r;
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * r) * Math.cos(b[1] * r) * Math.sin(dLng / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(h));
  }
  // live filters (defaults from config/pilot.yaml hard_filters; limits from the grid's reach)
  const FDEF = Object.assign({}, cfg.filters || { max_distance_to_sea_m: cfg.max_distance_to_sea_m, min_elevation_m: 1, max_elevation_m: 50, max_built_share: 0.5 });
  const F = Object.assign({}, FDEF);
  const LIM = cfg.filter_limits || { max_distance_to_sea_m: F.max_distance_to_sea_m, max_elevation_m: F.max_elevation_m };
  function inReach(p) { return p.dist_sea_m <= F.max_distance_to_sea_m && p.elevation_m != null && p.elevation_m >= F.min_elevation_m && p.elevation_m <= F.max_elevation_m; }
  function passes(p) { return inReach(p) && p.built_share <= F.max_built_share; }
  function sub(p, k) { return k === 'elevation' ? Math.max(0, Math.min(1, (p.elevation_m || 0) / F.max_elevation_m)) : (p['s_' + k] || 0); }
  function score(p) {
    if (!passes(p)) return null;
    let t = 0, w = 0;
    for (const k in weights) { t += sub(p, k) * weights[k]; w += weights[k]; }
    return w ? Math.round((t / w) * 100) : 0;
  }
  function colour(s) {
    if (s == null) return '#9a9a9a';
    return s >= 75 ? '#1a9641' : s >= 65 ? '#a6d96a' : s >= 55 ? '#fdcc8a' : s >= 45 ? '#fc8d59' : '#d7301f';
  }
  function links(c) {
    const ll = c[1] + ',' + c[0];
    return '<a target="_blank" rel="noopener" href="https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=' + ll + '">Street View</a> &middot; ' +
      '<a target="_blank" rel="noopener" href="https://www.google.com/maps/search/?api=1&query=' + ll + '">Google Maps</a>';
  }
  function rows(list) { return '<table>' + list.map(([l, v]) => '<tr><td>' + l + '</td><td>' + v + '</td></tr>').join('') + '</table>'; }

  // ---------- map ----------
  const map = L.map('map', { doubleClickZoom: false, preferCanvas: false });
  const streets = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap' }).addTo(map);
  // our own street map from open data (pipeline.basemap): used when tiles cannot load
  const ownMap = L.layerGroup();
  if (D.basemap) {
    map.createPane('ownbase').style.zIndex = 250; // above tiles, below hexagons and markers
    const cv = L.canvas({ padding: 0.3, pane: 'ownbase' });
    L.geoJSON(D.basemap.land, { pane: 'ownbase', renderer: cv, interactive: false, style: (f) => ({ stroke: false, fillColor: f.properties.kind === 'town' ? '#f4f1e8' : '#e9e6dc', fillOpacity: 1 }) }).addTo(ownMap);
    const roadStyle = (casing) => (f) => {
      const r = f.properties.r, w = [0, 5, 4, 3, 2, 1.2][r] || 1.5;
      return casing ? { color: '#b9b4a6', weight: w + 1.5, opacity: 1 }
        : { color: r <= 2 ? '#f6c46b' : f.properties.p ? '#ffffff' : '#ece4cf', weight: w, opacity: 1, dashArray: !f.properties.p && r >= 4 ? '3 2' : null };
    };
    L.geoJSON(D.basemap.roads, { pane: 'ownbase', renderer: cv, interactive: false, style: roadStyle(true) }).addTo(ownMap);
    L.geoJSON(D.basemap.roads, { pane: 'ownbase', renderer: cv, style: roadStyle(false), onEachFeature: (f, l) => { if (f.properties.n) l.bindTooltip(f.properties.n, { sticky: true }); } }).addTo(ownMap);
  }
  const satellite = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', { maxZoom: 19, attribution: 'Esri World Imagery' });

  // centroid per hexagon
  for (const f of D.grid.features) {
    const ring = f.geometry.coordinates[0];
    let x = 0, y = 0;
    for (let i = 0; i < ring.length - 1; i++) { x += ring[i][0]; y += ring[i][1]; }
    f.properties._c = [x / (ring.length - 1), y / (ring.length - 1)];
  }

  let zone = null; // set of h3 ids in the open zone
  let ready = false; // set once every panel is built
  const hexById = {};
  D.grid.features.forEach((f) => { hexById[f.properties.h3] = f.properties; });
  const isCand = (f) => f.properties.candidate && hexById[f.properties.h3] && passes(hexById[f.properties.h3]);
  D.buildings.features.forEach((f, i) => { f.properties._i = i; });
  const listingsByBuilding = {};
  for (const f of D.listings.features) {
    const b = f.properties.building_id;
    if (b != null) (listingsByBuilding[b] = listingsByBuilding[b] || []).push(f.properties);
  }
  const brl = (v) => v == null ? 'price on request' : 'R$ ' + Math.round(v).toLocaleString('pt-BR');
  function listingLine(q) {
    const kind = { house: 'House', land: 'Land', apartment: 'Apartment' }[q.type] || 'Property';
    let t = kind + (q.purpose === 'rent' ? ' for rent' : ' for sale') + ', ' + brl(q.price_brl) + (q.purpose === 'rent' ? '/month' : '');
    if (q.area_m2) t += ', ' + Math.round(q.area_m2) + ' m²';
    if (q.max_price_brl && q.min_price_brl && q.max_price_brl !== q.min_price_brl) t += ' (seen ' + brl(q.min_price_brl) + ' to ' + brl(q.max_price_brl) + ')';
    if (q.archived_price_brl) t += ', archived ' + (q.archived_at || '') + ' at ' + brl(q.archived_price_brl);
    t += q.placed === 'neighbourhood' ? ', location: neighbourhood only' : '';
    return '<a target="_blank" rel="noopener" href="' + q.url + '">' + t + '</a> <span class="muted">' + (q.agency || '') + '</span>';
  }
  function listingCard(q) {
    const kind = { house: 'House', land: 'Land', apartment: 'Apartment' }[q.type] || 'Property';
    const tags = [];
    if (q.opportunity) tags.push('<span class="tag opp">Opportunity' + (q.opportunity_city && q.opportunity_region ? ' (city + region)' : q.opportunity_city ? ' (city)' : ' (region)') + '</span>');
    if (q.potential_future) tags.push('<span class="tag pot" title="' + (q.potential_reason || '') + '">Potential future</span>');
    if (q.price_history) tags.push('<span class="tag hist">Price history ' + pct(q.price_change) + '</span>');
    if (q.check_data) tags.push('<span class="tag chk">Check data</span>');
    const vs = (v, z, label) => v == null ? '' : '<span class="' + (v < 0 ? 'neg' : 'pos') + '">' + pct(v) + '</span> vs ' + label + ' median (' + (z < 0 ? '' : '+') + fmt(z, 1) + ' SD)';
    return '<div class="card' + (q.opportunity ? ' opp' : '') + '"><div class="top"><a target="_blank" rel="noopener" href="' + q.url + '">' + kind + (q.town && q.town !== cfg.town ? ', ' + q.town : '') +
      (q.neighbourhood || q.hood ? ', ' + (q.neighbourhood || q.hood) : '') + '</a><span class="pm2">' + (q.price_m2 ? 'R$ ' + Math.round(q.price_m2).toLocaleString('pt-BR') + '/m²' : 'no R$/m²') + '</span></div>' +
      '<div class="muted">' + brl(q.price_brl) + (q.area_m2 ? ', ' + Math.round(q.area_m2).toLocaleString('pt-BR') + ' m²' + (q.price_m2_basis ? ' (' + q.price_m2_basis + ')' : '') : '') + ' &middot; ' + (q.agency || q.source || '') + '</div>' +
      '<div>' + [vs(q.vs_city_median, q.z_city, 'own town'), vs(q.vs_region_median, q.z_region, 'region')].filter(Boolean).join('<br>') + '</div>' + tags.join('') + '</div>';
  }
  function hexStyle(f) {
    const inZone = zone && zone.has(f.properties.h3);
    return {
      color: inZone ? '#111' : '#333',
      weight: inZone ? 1.2 : 0.3,
      fillColor: colour(score(f.properties)),
      fillOpacity: f.properties.dist_sea_m > F.max_distance_to_sea_m ? 0.04 : zone ? (inZone ? 0.25 : 0.12) : 0.65,
      opacity: f.properties.dist_sea_m > F.max_distance_to_sea_m ? 0.15 : 1,
    };
  }
  const hexLayer = L.geoJSON(D.grid, {
    style: hexStyle,
    onEachFeature: (f, l) => {
      l.bindTooltip(() => 'Score: ' + (score(f.properties) ?? 'fails filters'), { sticky: true });
      l.on('click', () => showHex(f.properties));
      l.on('dblclick', (e) => { L.DomEvent.stop(e); openZone(f.properties); });
    },
  }).addTo(map);
  const coastLayer = L.geoJSON(D.coast, { style: { color: '#1f78b4', weight: 2 }, interactive: false }).addTo(map);
  const potentialLayer = L.geoJSON(null, {
    style: { color: '#7b3294', weight: 2, fill: true, fillColor: '#7b3294', fillOpacity: 0.12, dashArray: '4 3' },
    onEachFeature: (f, l) => { l.bindTooltip('Potential future property: ' + (f.properties.potential_reason || ''), { sticky: true }); l.on('click', () => showHex(f.properties)); l.on('dblclick', (e) => { L.DomEvent.stop(e); openZone(f.properties); }); },
  });
  function refreshPotential() {
    potentialLayer.clearLayers();
    potentialLayer.addData({ type: 'FeatureCollection', features: D.grid.features.filter((f) => f.properties.potential_future && inReach(f.properties)) });
  }
  refreshPotential();
  function listingColour(q) { return q.check_data ? '#d7301f' : q.opportunity ? '#1a9641' : q.potential_future ? '#7b3294' : '#555'; }
  const priceLayer = L.layerGroup(D.listings.features.filter((f) => f.properties.placed === 'exact' && f.properties.purpose !== 'rent').map((f) =>
    L.circleMarker([f.geometry.coordinates[1], f.geometry.coordinates[0]], { radius: f.properties.opportunity ? 7 : 5, color: '#fff', weight: 1.5, fillColor: listingColour(f.properties), fillOpacity: 1 })
      .bindPopup(() => listingCard(f.properties)))).addTo(map);
  // if street tiles fail (offline, or a page that blocks outside images), switch to our own map once
  let tileErrors = 0;
  streets.on('tileerror', () => {
    if (++tileErrors === 3 && D.basemap && map.hasLayer(streets)) { map.removeLayer(streets); ownMap.addTo(map); }
  });
  L.control.layers({ Streets: streets, Satellite: satellite, 'Our map (offline)': ownMap }, { Hexagons: hexLayer, Coastline: coastLayer, 'Development potential': potentialLayer, 'Listings (by flag)': priceLayer }).addTo(map);
  map.fitBounds(hexLayer.getBounds());

  function restyle() {
    hexLayer.setStyle(hexStyle); renderTopZones(); refreshPotential();
    if (ready) renderGrowth();
    const n = D.grid.features.filter((f) => passes(f.properties)).length;
    $('pass-count').textContent = '(' + n + ' of ' + D.grid.features.length + ' hexagons pass)';
    $('maxd').textContent = F.max_distance_to_sea_m;
  }

  // ---------- zoning panel ----------
  $('town-name').textContent = cfg.town;
  $('maxd').textContent = F.max_distance_to_sea_m;
  const FSPEC = [
    ['max_distance_to_sea_m', 'Max distance from the sea', 100, LIM.max_distance_to_sea_m, 50, (v) => v + ' m'],
    ['min_elevation_m', 'Min elevation', 0, 30, 1, (v) => v + ' m'],
    ['max_elevation_m', 'Max elevation', 10, LIM.max_elevation_m, 5, (v) => v + ' m'],
    ['max_built_share', 'Max built share of a hexagon', 0.1, 1, 0.05, (v) => Math.round(v * 100) + '%'],
  ];
  function renderFilters() {
    $('filters').innerHTML = FSPEC.map(([k, l, mn, mx, st, f]) => '<label for="f_' + k + '">' + l + ': <b id="fv_' + k + '">' + f(F[k]) + '</b>' +
      (F[k] !== FDEF[k] ? ' <span class="muted">(default ' + f(FDEF[k]) + ')</span>' : '') +
      '<input id="f_' + k + '" type="range" min="' + mn + '" max="' + mx + '" step="' + st + '" value="' + F[k] + '"></label>').join('');
    FSPEC.forEach(([k, , , , , f]) => $('f_' + k).addEventListener('input', (e) => {
      F[k] = parseFloat(e.target.value);
      if (k === 'min_elevation_m' && F.min_elevation_m > F.max_elevation_m) F.max_elevation_m = F.min_elevation_m;
      if (k === 'max_elevation_m' && F.max_elevation_m < F.min_elevation_m) F.min_elevation_m = F.max_elevation_m;
      $('fv_' + k).textContent = f(F[k]);
      restyle();
    }));
    FSPEC.forEach(([k]) => $('f_' + k).addEventListener('change', renderFilters));
  }
  renderFilters();
  $('reset-filters').addEventListener('click', () => { Object.assign(F, FDEF); renderFilters(); restyle(); });
  $('sources').textContent = 'Sources: ' + cfg.sources + '. Built ' + cfg.built + '.';
  const box = $('sliders');
  for (const k in LABELS) {
    const id = 'w_' + k;
    box.insertAdjacentHTML('beforeend', '<label for="' + id + '">' + LABELS[k] + ': <b id="v_' + k + '">' + weights[k] + '</b>' +
      '<input id="' + id + '" type="range" min="0" max="3" step="0.5" value="' + weights[k] + '"></label>');
    $(id).addEventListener('input', (e) => { weights[k] = parseFloat(e.target.value); $('v_' + k).textContent = weights[k]; restyle(); });
  }
  function renderTopZones() {
    const scored = D.grid.features.map((f) => [score(f.properties), f.properties]).filter((x) => x[0] != null);
    scored.sort((a, b) => b[0] - a[0]);
    const picked = [];
    for (const [s, p] of scored) { // skip hexagons next to one already listed
      if (picked.every(([, q]) => km(p._c, q._c) > 0.6)) picked.push([s, p]);
      if (picked.length === 8) break;
    }
    $('top-zones').innerHTML = picked.map(([s, p], i) => '<li data-i="' + i + '">Score ' + s + ', ' + fmt(p.elevation_m) + ' m high, ' + fmt(p.dist_sea_m) + ' m from sea</li>').join('');
    $('top-zones').querySelectorAll('li').forEach((li) => li.addEventListener('click', () => openZone(picked[+li.dataset.i][1])));
  }
  renderTopZones();

  function showHex(p) {
    const target = zone ? $('selected') : null;
    const html = '<b>Hexagon score: ' + (score(p) ?? 'fails filters') + '</b>' + rows([
      ['Distance to sea', fmt(p.dist_sea_m) + ' m'], ['Elevation', fmt(p.elevation_m, 1) + ' m'], ['Built share', fmt(p.built_share * 100) + '%'],
      ['Census addresses within 500 m', p.addresses_500m], ['Sewer network (tract)', fmt(p.sewer_share * 100) + '%'],
      ['Nearest paved road', fmt(p.dist_paved_road_m) + ' m'], ['Nearest hospital', fmt(p.dist_hospital_km, 1) + ' km'],
      ['Land use', p.land_use || 'n/a'],
      ['Households 2010 → 2022', p.development_history ? fmt(p.hh_2010, 1) + ' → ' + fmt(p.hh_2022, 1) + (p.hh_growth != null ? ' (' + pct(p.hh_growth) + ')' : '') : 'no census history'],
      ['Potential future property', p.potential_future ? 'yes: ' + (p.potential_reason || '') : 'no'],
    ]) + '<p>' + links(p._c) + '</p>';
    if (target) { target.innerHTML = html; target.classList.remove('muted'); }
    else L.popup().setLatLng([p._c[1], p._c[0]]).setContent(html).openOn(map);
  }

  // ---------- detail view ----------
  let detailLayers = [];
  function clearDetail() { detailLayers.forEach((l) => map.removeLayer(l)); detailLayers = []; }

  function openZone(p) {
    clearDetail();
    map.closePopup();
    const members = D.grid.features.filter((f) => km(f.properties._c, p._c) * 1000 <= ZONE_RADIUS_M);
    zone = new Set(members.map((f) => f.properties.h3));
    hexLayer.setStyle(hexStyle);
    const bounds = L.geoJSON({ type: 'FeatureCollection', features: members }).getBounds();
    map.fitBounds(bounds.pad(0.25));

    // heatmap of open, elevated land in the zone
    const OH = D.openland.hex; // rows: [lat, lng, elevation, weight, hexagon number]
    const pts = D.openland.pts.filter((r) => { const h = OH[r[4]]; return zone.has(h) && hexById[h] && passes(hexById[h])
        && r[2] >= Math.max(F.min_elevation_m, 2) && r[2] <= F.max_elevation_m; })
      .map((r) => [r[0], r[1], r[3]]);
    if (pts.length && L.heatLayer) {
      const heat = L.heatLayer(pts, { radius: 16, blur: 14, maxZoom: 17, max: 2.5, gradient: { 0.3: '#ffffb2', 0.6: '#fd8d3c', 1: '#bd0026' } }).addTo(map);
      detailLayers.push(heat);
    }

    // buildings in and around the zone
    const blds = D.buildings.features.filter((f) => zone.has(f.properties.h3));
    const bl = L.geoJSON({ type: 'FeatureCollection', features: blds }, {
      style: (f) => isCand(f)
        ? { color: f.properties.redevelop ? '#7b3294' : '#e66101', weight: f.properties.redevelop ? 2.5 : 1.5, fillColor: '#fdb863', fillOpacity: 0.8 }
        : f.properties.redevelop ? { color: '#7b3294', weight: 2, fillColor: '#c2a5cf', fillOpacity: 0.8 }
        : { color: '#555', weight: 0.6, fillColor: '#bbb', fillOpacity: 0.6 },
      onEachFeature: (f, l) => l.on('click', (e) => { L.DomEvent.stop(e); showBuilding(f, l); }),
    }).addTo(map);
    detailLayers.push(bl);

    // services in view
    const c = p._c;
    const sv = D.services.features.map((f) => [km(c, f.geometry.coordinates), f]).sort((a, b) => a[0] - b[0]);
    const nearest = (kind) => sv.find(([, f]) => f.properties.kind === kind);
    const icons = { hospital: '#b2182b', 'food shop': '#2166ac', restaurant: '#762a83', pharmacy: '#1b7837' };
    const svl = L.layerGroup(sv.filter(([d]) => d <= 3).map(([, f]) =>
      L.circleMarker([f.geometry.coordinates[1], f.geometry.coordinates[0]], { radius: 5, color: '#fff', weight: 1, fillColor: icons[f.properties.kind], fillOpacity: 1 })
        .bindTooltip(f.properties.name + ' (' + f.properties.kind + ')'))).addTo(map);
    detailLayers.push(svl);

    // listings, portal links and agencies
    const hood = D.hoods.hex_to_hood[p.h3];
    const lst = D.listings.features.filter((f) => zone.has(f.properties.h3) || (f.properties.placed === 'neighbourhood' && f.properties.hood === hood));
    const lsl = L.layerGroup(lst.filter((f) => f.properties.placed === 'exact').map((f) =>
      L.circleMarker([f.geometry.coordinates[1], f.geometry.coordinates[0]], { radius: 7, color: '#fff', weight: 2, fillColor: f.properties.purpose === 'rent' ? '#2c7fb8' : '#1a9641', fillOpacity: 1 })
        .bindPopup(listingLine(f.properties)))).addTo(map);
    detailLayers.push(lsl);
    $('list-count').textContent = '(' + lst.length + ')';
    $('listings').innerHTML = lst.length
      ? lst.sort((a, b) => (b.properties.opportunity - a.properties.opportunity) || ((a.properties.price_m2 || 9e12) - (b.properties.price_m2 || 9e12))).slice(0, 25).map((f) => listingCard(f.properties)).join('')
      : '<p class="muted">No collected agency listings here yet. Run the listing collector, or use the portal links below.</p>';
    const portalLinks = (hood && D.hoods.hoods[hood]) || D.hoods.town_links;
    $('portals').innerHTML = (hood ? '<p class="muted">Neighbourhood: ' + hood + '</p>' : '') +
      Object.entries(portalLinks).map(([n, u]) => '<a target="_blank" rel="noopener" href="' + u + '">' + n + '</a>').join(' &middot; ');
    const ags = D.agencies.features.map((f) => [km(c, f.geometry.coordinates), f]).sort((a, b) => a[0] - b[0]).slice(0, 6);
    $('agencies').innerHTML = ags.map(([d, f]) => {
      const q = f.properties;
      const tel = q.phone ? q.phone.replace(/[^0-9+]/g, '') : null;
      const wa = tel ? ' &middot; <a target="_blank" rel="noopener" href="https://wa.me/' + tel.replace('+', '') + '">WhatsApp</a>' : '';
      const web = q.website ? ' &middot; <a target="_blank" rel="noopener" href="' + (q.website.includes('//') ? q.website : 'https://' + q.website) + '">site</a>' : '';
      return '<li style="cursor:default">' + q.name + ' <span class="muted">(' + d.toFixed(1) + ' km)</span>' + web + wa + '</li>';
    }).join('');

    // panel
    const props = members.map((f) => f.properties);
    const pass = props.filter((q) => passes(q));
    const avg = (k, arr = props) => arr.reduce((s, q) => s + (q[k] ?? 0), 0) / Math.max(arr.length, 1);
    const scores = pass.map(score);
    const elev = props.map((q) => q.elevation_m).filter((v) => v != null);
    const fmtNear = (n) => n ? n[1].properties.name + ' (' + n[0].toFixed(1) + ' km)' : 'none within 20 km';
    $('zone-title').textContent = 'Zone around score ' + (score(p) ?? 'n/a');
    $('zone-sub').textContent = members.length + ' hexagons (about ' + Math.round(members.length * 1.5) + ' ha), ' + pass.length + ' pass the filters.';
    $('zone-metrics').innerHTML = rows([
      ['Average score (passing)', scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : 'n/a'],
      ['Elevation range', elev.length ? fmt(Math.min(...elev)) + ' to ' + fmt(Math.max(...elev)) + ' m' : 'n/a'],
      ['Distance to sea (centre)', fmt(p.dist_sea_m) + ' m'],
      ['Built share (average)', fmt(avg('built_share') * 100) + '%'],
      ['Census addresses within 500 m', p.addresses_500m],
      ['Large buildings within 500 m', p.large_buildings_500m],
      ['Water network (tract)', fmt(p.water_share * 100) + '%'],
      ['Sewer network (tract)', fmt(p.sewer_share * 100) + '%'],
      ['Nearest road / paved / main', fmt(p.dist_road_m) + ' / ' + fmt(p.dist_paved_road_m) + ' / ' + fmt(p.dist_main_road_m) + ' m'],
      ['Nearest hospital', fmtNear(nearest('hospital'))],
      ['Nearest food shop', fmtNear(nearest('food shop'))],
      ['Nearest pharmacy', fmtNear(nearest('pharmacy'))],
      ['Restaurants within 2 km', sv.filter(([d, f]) => d <= 2 && f.properties.kind === 'restaurant').length],
      ['Open-land points (heatmap)', pts.length],
    ]) + '<p>' + links(c) + '</p>';

    const cands = blds.filter(isCand)
      .sort((a, b) => b.properties.open_around - a.properties.open_around).slice(0, 15);
    $('cand-count').textContent = '(' + blds.filter(isCand).length + ' of ' + blds.length + ' buildings)';
    $('cand-list').innerHTML = cands.map((f, i) => '<li data-i="' + i + '">' + fmt(f.properties.area_m2) + ' m² footprint, ' + fmt(f.properties.open_around * 100) + '% open around</li>').join('') || '<li class="muted">None in this zone.</li>';
    $('cand-list').querySelectorAll('li[data-i]').forEach((li) => li.addEventListener('click', () => {
      const f = cands[+li.dataset.i];
      const l = L.geoJSON(f);
      map.fitBounds(l.getBounds(), { maxZoom: 19 });
      showBuilding(f);
    }));
    $('selected').innerHTML = 'Click a building or hexagon.';
    $('selected').classList.add('muted');
    ['zoning-panel', 'prices-panel', 'growth-panel'].forEach((id) => { $(id).hidden = true; });
    $('detail-panel').hidden = false;
  }

  function showBuilding(f) {
    const p = f.properties;
    const ring = f.geometry.type === 'Polygon' ? f.geometry.coordinates[0] : f.geometry.coordinates[0][0];
    const c = ring.reduce((a, q) => [a[0] + q[0] / ring.length, a[1] + q[1] / ring.length], [0, 0]);
    $('selected').innerHTML = '<b>' + (isCand(f) ? 'Candidate house' : 'Building') + '</b>' + rows([
      ['Footprint', fmt(p.area_m2) + ' m²'], ['Floors', p.floors ? fmt(p.floors) : 'unknown'],
      ['Open land in 30 m around', fmt(p.open_around * 100) + '%'], ['Small house on open land (redevelopment)', p.redevelop ? 'yes' : 'no'], ['Hexagon score', p.zone_score ?? 'n/a'], ['Footprint source', p.source || 'n/a'],
    ]) + ((listingsByBuilding[p._i] || []).map((q) => '<p>' + listingLine(q) + '</p>').join('')) +
      '<p>' + links(c) + '</p><p class="muted">Year built, amenities and owner need the town property register or a registry certificate.</p>';
    $('selected').classList.remove('muted');
  }

  $('back').addEventListener('click', () => {
    clearDetail();
    zone = null;
    hexLayer.setStyle(hexStyle);
    map.fitBounds(hexLayer.getBounds());
    $('detail-panel').hidden = true;
    $('zoning-panel').hidden = false;
  });

  // ---------- tabs ----------
  document.querySelectorAll('#tabs button').forEach((b) => b.addEventListener('click', () => {
    if (zone) $('back').click();
    document.querySelectorAll('#tabs button').forEach((x) => x.classList.toggle('on', x === b));
    ['zoning-panel', 'prices-panel', 'growth-panel'].forEach((id) => { $(id).hidden = id !== b.dataset.tab; });
    $('detail-panel').hidden = true;
  }));
  $('back').addEventListener('click', () => {
    const active = document.querySelector('#tabs button.on').dataset.tab;
    ['zoning-panel', 'prices-panel', 'growth-panel'].forEach((id) => { $(id).hidden = id !== active; });
  });

  // ---------- prices panel ----------
  const V = D.valuation;
  const VL = D.valuation_listings || [];
  const byUrl = {};
  D.listings.features.forEach((f) => { byUrl[f.properties.url] = f; });
  let pickType = 'land';
  const TYPES = { land: 'Land', house: 'Houses', apartment: 'Apartments' };
  $('f-city-label').textContent = cfg.town + ' only';
  if (V) $('k-sd').textContent = V.opportunity_sd;
  const opps = VL.filter((q) => q.opportunity).length;
  $('opp-badge').textContent = opps ? String(opps) : '';
  const money = (v) => v == null ? 'n/a' : 'R$ ' + Math.round(v).toLocaleString('pt-BR');
  function kpi(label, value) { return '<div class="kpi"><b>' + value + '</b><span>' + label + '</span></div>'; }
  function renderPrices() {
    $('type-pick').innerHTML = Object.entries(TYPES).map(([k, l]) => '<button data-t="' + k + '" class="' + (k === pickType ? 'on' : '') + '">' + l + '</button>').join('');
    $('type-pick').querySelectorAll('button').forEach((b) => b.addEventListener('click', () => { pickType = b.dataset.t; renderPrices(); }));
    const c = V && V.stats.city[pickType] || {}, r = V && V.stats.region[pickType] || {};
    const minN = V ? V.min_sample : 5;
    const med = (s) => s.n >= minN ? money(s.median) + '/m²' : (s.n ? 'only ' + s.n + ' listings' : 'no data');
    const logSd = V && V.opportunity_scale === 'log';
    const sd = (s) => !(s.n >= minN && s.sd) ? 'n/a' :
      (logSd && s.log_sd ? '−' + Math.round((1 - Math.exp(-s.log_sd)) * 100) + '% / +' + Math.round((Math.exp(s.log_sd) - 1) * 100) + '%' : '± ' + money(s.sd));
    const tr = c.trend ? pct(c.trend.change) + ' (' + c.trend.from + ' → ' + c.trend.to + ')' : 'not enough history yet';
    $('kpis').innerHTML = kpi('median in ' + cfg.town, med(c)) + kpi('1 SD in ' + cfg.town, sd(c)) +
      kpi('median in the region', med(r)) + kpi('1 SD in the region', sd(r)) +
      kpi('purchase opportunities (' + TYPES[pickType].toLowerCase() + ')', VL.filter((q) => q.type === pickType && q.opportunity).length) + kpi('price trend in ' + cfg.town, tr);
    const av = V ? V.availability : {};
    const yes = (b) => b ? '✅' : '❌';
    $('avail').innerHTML = '<span>' + yes(av.price_history) + ' Price history</span><span>' + yes(av.development_history) + ' Development history</span><span>' + yes(av.construction_year) + ' Construction year</span>' +
      (V ? '<div class="muted">Region: ' + V.region.join(', ') + '. ' + V.counts.listings_region + ' listings, ' + V.counts.with_price_m2 + ' with price per m².</div>' : '');
    let rows = VL.filter((q) => q.type === pickType);
    if ($('f-opp').checked) rows = rows.filter((q) => q.opportunity);
    if ($('f-pot').checked) rows = rows.filter((q) => q.potential_future);
    if ($('f-city').checked) rows = rows.filter((q) => q.town === cfg.town);
    rows.sort((a, b) => (b.opportunity - a.opportunity) || ((a.z_city ?? a.z_region ?? 9) - (b.z_city ?? b.z_region ?? 9)));
    if (!VL.length) {
      $('price-list').innerHTML = '<div class="empty"><b>No prices collected yet.</b><br>From your own computer run<br><code>python -m pipeline.run prices</code><br>then reopen this page. See the README, section "Run the price analysis".</div>';
    } else {
      $('price-list').innerHTML = (rows.length ? '' : '<p class="muted">No listing matches these filters.</p>') +
        rows.slice(0, 60).map((q, i) => '<div data-i="' + i + '">' + listingCard(q) + '</div>').join('') + (rows.length > 60 ? '<p class="muted">' + (rows.length - 60) + ' more in output/valuation_listings.csv</p>' : '');
      $('price-list').querySelectorAll('[data-i]').forEach((el) => el.addEventListener('click', (e) => {
        if (e.target.tagName === 'A') return;
        const f = byUrl[rows[+el.dataset.i].url];
        if (f && f.properties.placed === 'exact') map.setView([f.geometry.coordinates[1], f.geometry.coordinates[0]], 17);
        else if (f && f.properties.h3) { const h = D.grid.features.find((g) => g.properties.h3 === f.properties.h3); if (h) map.setView([h.properties._c[1], h.properties._c[0]], 16); }
      }));
    }
    const bench = (V && V.benchmarks) || [];
    $('bench').innerHTML = bench.length ? bench.map((b) => '<p class="muted">FipeZap ' + b.period + ', apartments, asking price (<a target="_blank" rel="noopener" href="' + b.source + '">source</a>)</p>' +
      rows_(Object.entries(b.price_m2_brl).map(([t, v]) => [t, money(v) + '/m²' + (b.change_12m && b.change_12m[t] != null ? ' &middot; ' + pct(b.change_12m[t]) + ' in 12 months' : '')]))).join('') : '<p class="muted">No benchmarks.</p>';
  }
  const rows_ = rows;
  ['f-opp', 'f-pot', 'f-city'].forEach((id) => $(id).addEventListener('change', renderPrices));
  renderPrices();

  // ---------- development panel ----------
  let potentials = [];
  function renderGrowth() {
    potentials = D.grid.features.filter((f) => f.properties.potential_future && inReach(f.properties));
    const withHist = D.grid.features.filter((f) => f.properties.development_history && inReach(f.properties)).length;
    const blds = D.buildings.features.filter((f) => f.properties.redevelop && hexById[f.properties.h3] && inReach(hexById[f.properties.h3])).length;
    const inR = D.grid.features.filter((f) => inReach(f.properties)).length;
    $('growth-kpis').innerHTML = kpi('hexagons with potential', potentials.length + ' of ' + inR) +
      kpi('small houses on open land', blds) + kpi('hexagons with census history', withHist) +
      kpi('households growth, median hexagon', V && V.household_growth_median != null ? pct(V.household_growth_median) : 'n/a');
    const topPot = potentials.slice().sort((a, b) => (score(b.properties) ?? -1) - (score(a.properties) ?? -1)).slice(0, 10);
    $('potential-list').innerHTML = topPot.map((f, i) => '<li data-i="' + i + '">' + (f.properties.land_use === 'empty' ? 'Empty land' : 'Under-built') +
      ', score ' + (score(f.properties) ?? 'fails filters') + ', ' + fmt(f.properties.dist_sea_m) + ' m from sea' + (f.properties.hh_growth != null ? ', households ' + pct(f.properties.hh_growth) : '') + '</li>').join('') || '<li class="muted">None within the current filters.</li>';
    $('potential-list').querySelectorAll('li[data-i]').forEach((li) => li.addEventListener('click', () => openZone(topPot[+li.dataset.i].properties)));
  }
  ready = true;
  restyle();
  const togglePot = () => { if ($('show-potential').checked) potentialLayer.addTo(map); else map.removeLayer(potentialLayer); };
  $('show-potential').addEventListener('change', togglePot);
  document.querySelector('#tabs button[data-tab="growth-panel"]').addEventListener('click', () => {
    $('show-potential').checked = true; togglePot();
    if (potentials.length) map.fitBounds(potentialLayer.getBounds().pad(0.1));
  });
})();
