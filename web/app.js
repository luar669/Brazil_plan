/* Coastal property finder: zoning map + zone detail view. Data comes from data/*.js (window.DATA). */
(function () {
  const D = window.DATA;
  const cfg = D.config;
  const weights = Object.assign({}, cfg.weights);
  const LABELS = cfg.labels;
  const ZONE_RADIUS_M = 260; // a zone = the clicked hexagon and the two rings around it

  // ---------- helpers ----------
  const $ = (id) => document.getElementById(id);
  const fmt = (v, d = 0) => (v == null || Number.isNaN(v) ? 'n/a' : Number(v).toFixed(d));
  function km(a, b) { // haversine, [lng, lat]
    const R = 6371, r = Math.PI / 180;
    const dLat = (b[1] - a[1]) * r, dLng = (b[0] - a[0]) * r;
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * r) * Math.cos(b[1] * r) * Math.sin(dLng / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(h));
  }
  function score(p) {
    if (!p.passes) return null;
    let t = 0, w = 0;
    for (const k in weights) { t += (p['s_' + k] || 0) * weights[k]; w += weights[k]; }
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
  const satellite = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', { maxZoom: 19, attribution: 'Esri World Imagery' });

  // centroid per hexagon
  for (const f of D.grid.features) {
    const ring = f.geometry.coordinates[0];
    let x = 0, y = 0;
    for (let i = 0; i < ring.length - 1; i++) { x += ring[i][0]; y += ring[i][1]; }
    f.properties._c = [x / (ring.length - 1), y / (ring.length - 1)];
  }

  let zone = null; // set of h3 ids in the open zone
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
  function hexStyle(f) {
    const inZone = zone && zone.has(f.properties.h3);
    return {
      color: inZone ? '#111' : '#333',
      weight: inZone ? 1.2 : 0.3,
      fillColor: colour(score(f.properties)),
      fillOpacity: zone ? (inZone ? 0.25 : 0.12) : 0.65,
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
  L.control.layers({ Streets: streets, Satellite: satellite }, { Hexagons: hexLayer, Coastline: coastLayer }).addTo(map);
  map.fitBounds(hexLayer.getBounds());

  function restyle() { hexLayer.setStyle(hexStyle); renderTopZones(); }

  // ---------- zoning panel ----------
  $('town-name').textContent = cfg.town;
  $('maxd').textContent = cfg.max_distance_to_sea_m;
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
    const pts = D.openland.features.filter((f) => zone.has(f.properties.h3))
      .map((f) => [f.geometry.coordinates[1], f.geometry.coordinates[0], f.properties.weight]);
    if (pts.length && L.heatLayer) {
      const heat = L.heatLayer(pts, { radius: 16, blur: 14, maxZoom: 17, max: 2.5, gradient: { 0.3: '#ffffb2', 0.6: '#fd8d3c', 1: '#bd0026' } }).addTo(map);
      detailLayers.push(heat);
    }

    // buildings in and around the zone
    const blds = D.buildings.features.filter((f) => zone.has(f.properties.h3));
    const bl = L.geoJSON({ type: 'FeatureCollection', features: blds }, {
      style: (f) => f.properties.candidate
        ? { color: '#e66101', weight: 1.5, fillColor: '#fdb863', fillOpacity: 0.8 }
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
      ? '<ol>' + lst.sort((a, b) => (a.properties.price_brl || 9e12) - (b.properties.price_brl || 9e12)).slice(0, 25).map((f) => '<li>' + listingLine(f.properties) + '</li>').join('') + '</ol>'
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
    const pass = props.filter((q) => q.passes);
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

    const cands = blds.filter((f) => f.properties.candidate)
      .sort((a, b) => b.properties.open_around - a.properties.open_around).slice(0, 15);
    $('cand-count').textContent = '(' + blds.filter((f) => f.properties.candidate).length + ' of ' + blds.length + ' buildings)';
    $('cand-list').innerHTML = cands.map((f, i) => '<li data-i="' + i + '">' + fmt(f.properties.area_m2) + ' m² footprint, ' + fmt(f.properties.open_around * 100) + '% open around</li>').join('') || '<li class="muted">None in this zone.</li>';
    $('cand-list').querySelectorAll('li[data-i]').forEach((li) => li.addEventListener('click', () => {
      const f = cands[+li.dataset.i];
      const l = L.geoJSON(f);
      map.fitBounds(l.getBounds(), { maxZoom: 19 });
      showBuilding(f);
    }));
    $('selected').innerHTML = 'Click a building or hexagon.';
    $('selected').classList.add('muted');
    $('zoning-panel').hidden = true;
    $('detail-panel').hidden = false;
  }

  function showBuilding(f) {
    const p = f.properties;
    const ring = f.geometry.type === 'Polygon' ? f.geometry.coordinates[0] : f.geometry.coordinates[0][0];
    const c = ring.reduce((a, q) => [a[0] + q[0] / ring.length, a[1] + q[1] / ring.length], [0, 0]);
    $('selected').innerHTML = '<b>' + (p.candidate ? 'Candidate house' : 'Building') + '</b>' + rows([
      ['Footprint', fmt(p.area_m2) + ' m²'], ['Floors', p.floors ? fmt(p.floors) : 'unknown'],
      ['Open land in 30 m around', fmt(p.open_around * 100) + '%'], ['Hexagon score', p.zone_score ?? 'n/a'], ['Footprint source', p.source || 'n/a'],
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
})();
