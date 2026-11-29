/* A separate, lazy node map. No coverage grids or survey layers. */
(() => {
 'use strict';
 function init(){
  const nav=document.getElementById('dashboardTabs'),main=document.querySelector('main');if(!nav||!main)return;
  const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  const tab=el('button','Node map');tab.id='dashboard-tab-nodemap';tab.type='button';tab.setAttribute('role','tab');tab.setAttribute('aria-controls','dashboard-panel-nodemap');tab.setAttribute('aria-selected','false');tab.tabIndex=-1;
  const panel=el('section',null,'dashboard-panel');panel.id='dashboard-panel-nodemap';panel.hidden=true;panel.setAttribute('role','tabpanel');panel.setAttribute('aria-labelledby',tab.id);
  const title=el('h2','Node map'),tools=el('div',null,'console-toolbar'),fit=el('button','Fit all nodes'),status=el('span','Open to load nodes.');fit.type='button';status.setAttribute('role','status');const home=el('button','Focus receiver'),focus=el('button','Zoom to selected');home.type=focus.type='button';focus.disabled=true;tools.append(fit,home,focus,status);
  const canvas=el('div');canvas.id='allNodeMap';canvas.style.cssText='height:65vh;min-height:340px;max-height:850px;border-radius:12px;overflow:hidden';canvas.setAttribute('aria-label','Map of all nodes with known locations');
  const card=el('section',null,'card'),heading=el('h3','Selected node'),hint=el('p','Click a node for details.'),table=el('table'),body=el('tbody');table.append(body);card.append(heading,hint,table);panel.append(title,tools,canvas,card);main.append(panel);nav.append(tab);
  let map=null,layer=null,rows=[],selected=null,inFlight=null,first=true;const markers=new Map();
  function keyFor(n){return n.map_key||(n.node_num!=null?'node:'+n.node_num:n.node_id||'site:'+(n.site_name||[n.latitude,n.longitude].join(',')));}
  function show(n){
   selected=keyFor(n);focus.disabled=false;heading.textContent=n.site_name||n.long_name||n.short_name||selected;
   hint.textContent='Latest stored details · signal is the last radio hop.';body.replaceChildren();
   const fields=[['Node ID',n.node_id],['Short name',n.short_name],['Hardware',n.site_hardware||n.hw_model],['Role',n.role],['Location',Number(n.latitude).toFixed(5)+', '+Number(n.longitude).toFixed(5)],['Position source',n.location_source],['Last RF receipt',n.last_observed?new Date(n.last_observed).toLocaleString():null],['SNR',n.last_snr==null?null:Number(n.last_snr).toFixed(1)+' dB'],['RSSI',n.last_rssi==null?null:Number(n.last_rssi).toFixed(0)+' dBm'],['Hops',n.last_hops===0?'Direct':n.last_hops],['Antenna',n.antenna],['Antenna gain',n.antenna_gain_dbi==null?null:n.antenna_gain_dbi+' dBi'],['Height above ground',n.agl_ft==null?null:n.agl_ft+' ft'],['Notes',n.notes]];
   for(const [label,value] of fields){const tr=el('tr'),th=el('th',label),td=el('td',value==null||value===''?'—':String(value));th.scope='row';td.style.overflowWrap='anywhere';tr.append(th,td);body.append(tr);}
   for(const [id,item] of markers)item.marker.setStyle({radius:id===selected?10:6,weight:id===selected?4:2});
  }
  function accessibleMarker(item,name){
   const path=item.marker.getElement();if(!path)return;
   path.setAttribute('role','button');path.setAttribute('tabindex','0');path.setAttribute('aria-label',name+' · show map details');
   if(item.path!==path){path.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();show(item.node);}});item.path=path;}
  }
  function load(){
   if(panel.hidden||document.hidden)return Promise.resolve(false);
   if(inFlight)return inFlight;
   if(navigator.onLine===false){status.textContent='Offline. Saved nodes remain visible.';return Promise.resolve(false);}
   status.textContent='Loading nodes…';
   inFlight=(async()=>{try{
    if(!map){map=L.map(canvas,{scrollWheelZoom:true,renderer:L.svg()});MeshOfflineMap.attach(map);layer=L.layerGroup().addTo(map);map.setView([0,0],2);}
    const data=window.DashboardReads?await window.DashboardReads.json('/api/map'):await (async()=>{const response=await fetch('/api/map',{cache:'no-store',signal:AbortSignal.timeout(15000)});if(!response.ok)throw Error('HTTP '+response.status);return response.json();})();
    if(panel.hidden||document.hidden)return false;
    rows=data.filter(n=>typeof n.latitude==='number'&&typeof n.longitude==='number'&&Math.abs(n.latitude)<=90&&Math.abs(n.longitude)<=180&&(n.latitude!==0||n.longitude!==0));const present=new Set();
    for(const n of rows){const id=keyFor(n),signature=JSON.stringify(n);present.add(id);let item=markers.get(id);if(item?.signature===signature)continue;
     const color=typeof mapNodeStyle==='function'?mapNodeStyle(n).color:'#67ea94',name=n.site_name||n.long_name||n.short_name||id;
     if(item){item.node=n;item.signature=signature;item.marker.setLatLng([n.latitude,n.longitude]);item.marker.setStyle({color,fillColor:color});item.marker.setTooltipContent(el('span',name));}
     else{const marker=L.circleMarker([n.latitude,n.longitude],{radius:id===selected?10:6,weight:id===selected?4:2,color,fillColor:color,fillOpacity:.85}).addTo(layer);item={marker,node:n,signature};marker.bindTooltip(el('span',name));marker.on('click',()=>show(item.node));markers.set(id,item);}
     accessibleMarker(item,name);
    }
    for(const [id,item] of markers)if(!present.has(id)){layer.removeLayer(item.marker);markers.delete(id);}
    if(selected){const n=rows.find(n=>keyFor(n)===selected);if(n)show(n);else{selected=null;focus.disabled=true;heading.textContent='Selected node';body.replaceChildren();hint.textContent='This node no longer has a mapped location.';}}
    map.invalidateSize({pan:false});if(first){fitNodes();first=false;}for(const n of rows){const item=markers.get(keyFor(n));accessibleMarker(item,n.site_name||n.long_name||n.short_name||n.node_id);}status.textContent=rows.length+' located nodes · updated '+new Date().toLocaleTimeString();
    return true;
   }catch(e){if(panel.hidden||document.hidden)return false;status.textContent='Could not refresh. Previous nodes remain visible.';throw e;}})().finally(()=>{inFlight=null;});
   return inFlight;
  }
  function fitNodes(){if(!map)return;if(rows.length)map.fitBounds(rows.map(n=>[n.latitude,n.longitude]),{padding:[30,30],maxZoom:12});else map.setView([@@HOME_LAT@@,@@HOME_LON@@],10);}
  fit.addEventListener('click',fitNodes);home.addEventListener('click',()=>{if(map)map.setView([@@HOME_LAT@@,@@HOME_LON@@],12);});focus.addEventListener('click',()=>{const n=rows.find(n=>keyFor(n)===selected);if(map&&n)map.setView([n.latitude,n.longitude],13);});
  tab.addEventListener('click',()=>{main.querySelectorAll('.dashboard-panel').forEach(p=>p.hidden=p!==panel);nav.querySelectorAll('[role=tab]').forEach(b=>{b.setAttribute('aria-selected',String(b===tab));b.tabIndex=b===tab?0:-1;});requestAnimationFrame(()=>{map?.invalidateSize({pan:false});load().catch(()=>{});});});
  nav.addEventListener('click',e=>{if(e.target.closest('[role=tab]')!==tab){panel.hidden=true;tab.setAttribute('aria-selected','false');tab.tabIndex=-1;}});
  window.RFRefresh?.every('nodemap',load,30000,{label:'Node map'});
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
