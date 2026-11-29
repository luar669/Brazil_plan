"""Write a standalone interactive zoning map (one HTML file) from output/grid.geojson.

Usage: python -m pipeline.make_map [config/pilot.yaml]
Output: output/zoning_map.html (open in any browser)

The map recomputes the score in the browser when you move the weight sliders.
"""
import json
import sys
from pathlib import Path

import yaml

OUT = Path("output")

LABELS = {
    "elevation": "Elevation (higher, up to 50 m)",
    "unbuilt": "Open land in the hexagon",
    "electricity": "Electricity (proxy: buildings nearby)",
    "water": "Water network (census tract)",
    "sewage": "Sewer network (census tract)",
    "road_access": "Road access and paving",
    "hospital": "Hospital distance",
    "amenities": "Shops and restaurants within 2 km",
    "low_densification": "Low densification risk",
}

FIELDS = [
    ("dist_sea_m", "Distance to sea", "m"),
    ("elevation_m", "Elevation", "m"),
    ("built_share", "Built share", ""),
    ("buildings", "Buildings in hexagon", ""),
    ("addresses_500m", "Census addresses within 500 m", ""),
    ("large_buildings_500m", "Large buildings within 500 m", ""),
    ("water_share", "Households on water network", ""),
    ("sewer_share", "Households on sewer network", ""),
    ("dist_road_m", "Nearest road", "m"),
    ("dist_paved_road_m", "Nearest paved road", "m"),
    ("dist_main_road_m", "Nearest main road", "m"),
    ("dist_hospital_km", "Nearest hospital", "km"),
    ("dist_supermarket_km", "Nearest food shop", "km"),
    ("shops_2km", "Shops within 2 km", ""),
    ("restaurants_2km", "Restaurants within 2 km", ""),
    ("census_tract", "Census tract", ""),
]

TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Coastal zoning map</title>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>
<style>
:root{--bg:#fff;--fg:#1d1d1f;--muted:#666;--panel:#f6f6f4;--line:#ddd}
@media (prefers-color-scheme: dark){:root{--bg:#161616;--fg:#eee;--muted:#aaa;--panel:#222;--line:#333}}
html,body{margin:0;height:100%;background:var(--bg);color:var(--fg);font:14px/1.4 system-ui,sans-serif}
#wrap{display:flex;height:100%}
#map{flex:1}
#side{width:320px;overflow:auto;padding:16px;background:var(--panel);border-left:1px solid var(--line);box-sizing:border-box}
h1{font-size:17px;margin:0 0 4px}
.muted{color:var(--muted);font-size:12px}
label{display:block;margin-top:10px;font-size:13px}
input[type=range]{width:100%}
.legend span{display:inline-block;width:28px;height:10px}
table{border-collapse:collapse;width:100%;font-size:12px}
td{padding:2px 4px;border-bottom:1px solid var(--line)}
@media (max-width:700px){#wrap{flex-direction:column}#side{width:100%;height:45%}}
</style></head><body>
<div id="wrap"><div id="map"></div><div id="side">
<h1>__TOWN__</h1>
<div class="muted">Hexagons within __MAXD__ m of the sea. Grey = fails a hard filter (elevation outside __EMIN__ to __EMAX__ m, or over __BUILT__% built). Click a hexagon for details.</div>
<div class="legend" style="margin-top:8px"><span style="background:#d7301f"></span><span style="background:#fc8d59"></span><span style="background:#fdcc8a"></span><span style="background:#a6d96a"></span><span style="background:#1a9641"></span> <span class="muted">low to high score</span></div>
<h2 style="font-size:14px;margin:14px 0 0">Weights</h2>
<div id="sliders"></div>
<h2 style="font-size:14px;margin:14px 0 4px">Selected hexagon</h2>
<div id="info" class="muted">None selected.</div>
<p class="muted">Sources: IBGE BC25 and Census 2022, Copernicus DEM, Overture Maps (OSM, Google, Microsoft). Built __DATE__.</p>
</div></div>
<script>
const grid = __GRID__;
const coast = __COAST__;
const labels = __LABELS__;
const fields = __FIELDS__;
const weights = __WEIGHTS__;
const map = L.map('map');
const osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; OpenStreetMap'}).addTo(map);
const sat = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',{maxZoom:19,attribution:'Esri World Imagery'});
function colour(s){ if(s==null) return '#999'; return s>=75?'#1a9641':s>=65?'#a6d96a':s>=55?'#fdcc8a':s>=45?'#fc8d59':'#d7301f'; }
function score(p){ if(!p.passes) return null; let t=0,w=0; for(const k in weights){ t+=(p['s_'+k]||0)*weights[k]; w+=weights[k]; } return w?Math.round(t/w*100):0; }
function fmt(v){ return v==null?'n/a':(typeof v==='number'&&!Number.isInteger(v)?v.toFixed(2):v); }
let selected=null;
function details(p){
  let h='<b>Score: '+(score(p)??'fails filters')+'</b><table>';
  for(const [k,l,u] of fields) h+='<tr><td>'+l+'</td><td>'+fmt(p[k])+(u?' '+u:'')+'</td></tr>';
  h+='</table><b style="display:block;margin-top:6px">Sub-scores (0 to 1)</b><table>';
  for(const k in labels) h+='<tr><td>'+labels[k]+'</td><td>'+fmt(p['s_'+k])+'</td></tr>';
  const c=p._c; h+='</table><p><a target="_blank" href="https://www.google.com/maps/@?api=1&map_action=pano&viewpoint='+c[1]+','+c[0]+'">Street View</a> &middot; <a target="_blank" href="https://www.google.com/maps/search/?api=1&query='+c[1]+','+c[0]+'">Google Maps</a></p>';
  return h;
}
const layer = L.geoJSON(grid,{style:f=>({color:'#333',weight:0.3,fillOpacity:0.65,fillColor:colour(score(f.properties))}),
  onEachFeature:(f,l)=>{ const b=l.getBounds().getCenter(); f.properties._c=[b.lng,b.lat];
    l.on('click',()=>{ document.getElementById('info').innerHTML=details(f.properties); document.getElementById('info').classList.remove('muted'); });
    l.bindTooltip(()=> 'Score: '+(score(f.properties)??'fails filters'),{sticky:true}); }}).addTo(map);
const coastLayer = L.geoJSON(coast,{style:{color:'#1f78b4',weight:2}}).addTo(map);
L.control.layers({'Streets':osm,'Satellite':sat},{'Hexagons':layer,'Coastline':coastLayer}).addTo(map);
map.fitBounds(layer.getBounds());
function restyle(){ layer.setStyle(f=>({fillColor:colour(score(f.properties))})); }
const box=document.getElementById('sliders');
for(const k in labels){ const id='w_'+k; box.insertAdjacentHTML('beforeend','<label for="'+id+'">'+labels[k]+': <b id="v_'+k+'">'+weights[k]+'</b><input id="'+id+'" type="range" min="0" max="3" step="0.5" value="'+weights[k]+'"></label>');
  document.getElementById(id).addEventListener('input',e=>{ weights[k]=parseFloat(e.target.value); document.getElementById('v_'+k).textContent=weights[k]; restyle(); }); }
</script></body></html>
"""


def main(cfg_path="config/pilot.yaml"):
    import datetime

    cfg = yaml.safe_load(open(cfg_path))
    hf = cfg["hard_filters"]
    grid = json.loads((OUT / "grid.geojson").read_text())
    coast = json.loads((OUT / "coast.geojson").read_text())
    html = (
        TEMPLATE.replace("__TOWN__", cfg["town"]["name"])
        .replace("__MAXD__", str(hf["max_distance_to_sea_m"]))
        .replace("__EMIN__", str(hf["min_elevation_m"]))
        .replace("__EMAX__", str(hf["max_elevation_m"]))
        .replace("__BUILT__", str(int(hf["max_built_share"] * 100)))
        .replace("__DATE__", datetime.date.today().isoformat())
        .replace("__GRID__", json.dumps(grid, separators=(",", ":")))
        .replace("__COAST__", json.dumps(coast, separators=(",", ":")))
        .replace("__LABELS__", json.dumps(LABELS))
        .replace("__FIELDS__", json.dumps(FIELDS))
        .replace("__WEIGHTS__", json.dumps(cfg["weights"]))
    )
    (OUT / "zoning_map.html").write_text(html)
    print(f"wrote {OUT / 'zoning_map.html'} ({len(html) // 1024} KB)")


if __name__ == "__main__":
    main(*sys.argv[1:])
