/* One coverage workspace: choose an area, filter evidence, then inspect it. */
(() => {
 'use strict';
 const preferencesKey='meshcrap:coverage-view:v1';
 const cellChoices=[['current','Current evidence'],['observed','Current + stale evidence'],['stale','Stale evidence'],['gaps','Untested cells'],['all','All cells'],['off','Grid off']];
 const nodeChoices=[['all','All nodes'],['local','Local nodes'],['infrastructure','Infrastructure'],['sites','Installed sites'],['none','Hide nodes']];
 const el=(tag,text,cls)=>{const node=document.createElement(tag);if(text!=null)node.textContent=text;if(cls)node.className=cls;return node;};
 function init(){
  const area=document.getElementById('coverageArea'),canvas=document.getElementById('meshmap');
  if(!area||!canvas||document.getElementById('coverageMapToolbar'))return;
  const oldPicker=area.closest('section'),summary=oldPicker.closest('.card'),mapCard=canvas.closest('.card');
  if(!summary||!mapCard)return;
  const legacyInputs=['showAllNodes','showCoverage','testedCoverageOnly'].map(id=>document.getElementById(id)).filter(Boolean);
  let saved={};try{const value=JSON.parse(localStorage.getItem(preferencesKey)||'{}');if(value&&typeof value==='object'&&!Array.isArray(value))saved=value;}catch{}
  const toolbar=el('section',null,'coverage-map-toolbar');toolbar.id='coverageMapToolbar';toolbar.setAttribute('aria-label','Coverage map controls');
  const areaRow=el('div',null,'coverage-map-area-row');
  const areaLabel=el('label','Coverage area','coverage-map-field');areaLabel.htmlFor=area.id;areaLabel.append(area);area.hidden=false;
  const actions=el('div',null,'coverage-map-actions');
  const reuseButton=(handler,text)=>{const button=mapCard.querySelector('button[onclick="'+handler+'"]')||el('button');button.type='button';button.textContent=text;return button;};
  const fitArea=reuseButton('focusCoverageArea()','Fit area'),receiver=reuseButton('focusReceiverMap()','Receiver'),fitNodes=reuseButton('fitLocatedNodes()','Fit nodes');
  receiver.setAttribute('aria-label','Center map on the receiver');fitNodes.setAttribute('aria-label','Fit visible nodes');
  fitNodes.title='Fit nodes matching your filters, across all coverage areas.';
  actions.append(fitArea,receiver,fitNodes);areaRow.append(areaLabel,actions);
  const filters=el('div',null,'coverage-map-filters');
  function makeSelect(id,title,choices,value){const label=el('label',title,'coverage-map-field'),select=el('select');select.id=id;label.htmlFor=id;for(const [key,text]of choices){const option=el('option',text);option.value=key;select.append(option);}select.value=choices.some(([key])=>key===value)?value:choices[0][0];label.append(select);filters.append(label);return select;}
  const cells=makeSelect('coverageCellFilter','Coverage cells',cellChoices,cellChoices.some(([key])=>key===saved.cells)?saved.cells:'observed');
  const nodes=makeSelect('mapNodeScope','Nodes',nodeChoices,saved.nodes||'all');
  const searchField=el('div',null,'coverage-map-field coverage-map-search'),searchLabel=el('label','Find a node'),search=el('input');search.type='search';search.id='mapNodeSearch';search.maxLength=120;search.placeholder='Name or node ID';search.value=typeof saved.search==='string'?saved.search.slice(0,120):'';searchLabel.htmlFor=search.id;
  const clear=el('button','Clear search');clear.type='button';
  const reset=el('button','Reset filters');reset.type='button';reset.title='Reset cells, nodes and optional layers; keep your area and map view.';
  const searchRow=el('div',null,'coverage-map-search-row');searchRow.append(search,clear);searchField.append(searchLabel,searchRow);filters.append(searchField);actions.append(reset);
  const scope=el('p','Coverage: last 30 days · Nodes: latest stored positions','coverage-map-scope');
  const status=el('div',null,'coverage-map-status');status.id='mapSelectionStatus';status.setAttribute('role','status');
  const nodeCount=el('span','Loading nodes…'),cellCount=el('span','Loading coverage…');nodeCount.id='mapNodeCount';cellCount.id='mapCellCount';status.append(nodeCount,cellCount);
  const context=el('div',null,'coverage-map-context');context.append(scope,status);
  const layers=el('details',null,'coverage-map-layers');layers.append(el('summary','Layers & legend'));
  const layerOptions=el('div',null,'coverage-map-layer-options');
  const rings=document.getElementById('showRangeRings'),ringsLabel=rings?.closest('label');if(ringsLabel){rings.checked=saved.rings===true;layerOptions.append(ringsLabel);}
  const tripLabel=el('label'),trip=el('input');trip.id='showSurveyRoute';trip.type='checkbox';trip.checked=saved.trip===true;tripLabel.append(trip,el('span','Recorded trip evidence'));layerOptions.append(tripLabel);
  const tripTools=el('div',null,'coverage-map-trip');const tripStatus=el('span','Choose a recorded trip in Survey');tripStatus.id='mapTripStatus';
  const chooseTrip=el('button','Choose trip');chooseTrip.type='button';chooseTrip.addEventListener('click',()=>document.getElementById('dashboard-tab-survey')?.click());tripTools.append(tripStatus,chooseTrip);
  const legends=[...mapCard.querySelectorAll('.map-legend')];const regions=mapCard.querySelector('details');
  for(const legend of legends)for(const span of legend.querySelectorAll('span'))if(span.textContent.trim()==='■ Proven')span.textContent='■ Demonstrated';
  layers.append(layerOptions,tripTools,...legends);if(regions)layers.append(regions);
  layers.append(el('p','Cells summarize recorded receptions, not guaranteed two-way coverage. Current evidence is within 30 days; stale evidence is older. Area totals describe the full area, regardless of visible filters. Tracks and range rings do not prove radio coverage.','coverage-map-note'));
  // Retain legacy inputs for existing integrations, without duplicate controls.
  const legacy=el('div',null,'coverage-legacy-controls');legacy.hidden=true;
  for(const input of legacyInputs){const oldLabel=input.closest('label');legacy.append(input);oldLabel?.remove();}
  const heading=mapCard.querySelector('h2');heading.textContent='Coverage map';heading.hidden=true;
  toolbar.append(areaRow,filters,context,layers,legacy);
  mapCard.replaceChildren(heading,toolbar,canvas);summary.before(mapCard);oldPicker.remove();
  document.getElementById('coverageAreaNav')?.setAttribute('hidden','');
  document.getElementById('dashboard-panel-map')?.classList.remove('western-theme');
  function syncLegacy(){const all=document.getElementById('showAllNodes'),grid=document.getElementById('showCoverage'),tested=document.getElementById('testedCoverageOnly');if(all)all.checked=nodes.value!=='sites';if(grid)grid.checked=cells.value!=='off';if(tested)tested.checked=!['all','gaps'].includes(cells.value);clear.disabled=!search.value;}
  function save(){syncLegacy();try{localStorage.setItem(preferencesKey,JSON.stringify({cells:cells.value,nodes:nodes.value,search:search.value.slice(0,120),rings:!!rings?.checked,trip:trip.checked}));}catch{}}
  const updateNodes=()=>{save();if(typeof loadMap==='function')Promise.resolve(loadMap()).catch(()=>{nodeCount.textContent='Nodes unavailable. Previous map remains visible.';});};
  cells.addEventListener('change',()=>{save();if(typeof renderCoverageLayer==='function')renderCoverageLayer(true);});
  nodes.addEventListener('change',updateNodes);
  let searchTimer=null;
  search.addEventListener('input',()=>{save();clearTimeout(searchTimer);searchTimer=setTimeout(updateNodes,180);});
  clear.addEventListener('click',()=>{clearTimeout(searchTimer);search.value='';updateNodes();});
  trip.addEventListener('change',()=>{save();window.dispatchEvent(new Event('dashboard:map-layers'));});
  rings?.addEventListener('change',save);
  reset.addEventListener('click',()=>{clearTimeout(searchTimer);cells.value='observed';nodes.value='all';search.value='';if(rings)rings.checked=false;trip.checked=false;save();if(typeof renderCoverageLayer==='function')renderCoverageLayer(true);if(typeof renderRangeRings==='function')renderRangeRings();updateNodes();window.dispatchEvent(new Event('dashboard:map-layers'));});
  syncLegacy();window.dispatchEvent(new Event('dashboard:map-layers'));
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
