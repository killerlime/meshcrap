const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('source/dashboard/templates/index.html','utf8');
const source=html.slice(html.indexOf('let surveyRouteLayer='),html.indexOf('function renderSurvey(d)'));
const events={},calls=[],markers=[],rectangles=[],drawOrder=[],panes={},toggle={checked:false,dispatchEvent(){events['dashboard:map-layers']();}},status={};
const map={invalidateSize:()=>calls.push('size'),fitBounds:()=>calls.push('fit'),getPane:name=>panes[name],createPane:name=>(panes[name]={style:{}})};
const layer=()=>({remove:()=>calls.push('remove'),addTo:()=>calls.push('add')});
const elements={showSurveyRoute:toggle,mapTripStatus:status,'dashboard-tab-map':{click:()=>calls.push('open-map')}};
const context={document:{getElementById:id=>elements[id]||null},
 window:{addEventListener:(event,fn)=>events[event]=fn},meshMap:null,mapInteracting:false,mapPopupOpen:false,mapNodeHoverOpen:false,mapViewChosen:false,
 L:{layerGroup:layer,polyline:()=>({addTo(){drawOrder.push('route');}}),rectangle:(bounds,options)=>{const rectangle={bounds,options,addTo(){drawOrder.push('cell');}};rectangles.push(rectangle);return rectangle;},circleMarker:(coords,options)=>{const marker={coords,options,addTo(){drawOrder.push('point');},bindTooltip(text){this.tooltip=text;return this;}};markers.push(marker);return marker;},latLngBounds:p=>p},
 loadSurvey:()=>calls.push('load-surveys'),requestAnimationFrame:fn=>fn(),Event:class{},esc:s=>String(s).replaceAll('<','&lt;')};
context.initMap=()=>{context.meshMap=map;calls.push('init');};vm.createContext(context);vm.runInContext(source,context);
const trip={survey_id:7,started_at:'2026-01-01T12:00:00Z',routes:[{segments:[[[40,-100],[40.1,-100.1]]]}]};
context.renderSurveyRoute(trip);assert.equal(calls.length,0,'trip data alone must not enable its overlay');assert.match(status.textContent,/hidden/);
context.viewSurveyOnMap(trip);assert.equal(toggle.checked,true);assert.deepEqual(calls,['open-map','init','add','size','fit']);assert.equal(context.mapViewChosen,true);assert.match(status.textContent,/Survey 7/);

toggle.checked=false;events['dashboard:map-layers']();assert.equal(calls.at(-1),'remove','turning the layer off removes previous trip evidence');
context.renderSurveyRoute(null);toggle.checked=true;events['dashboard:map-layers']();assert.equal(calls.at(-1),'load-surveys','enabling an unloaded trip requests only saved survey data');
calls.length=0;context.viewSurveyOnMap({survey_id:8,routes:[],phone:{evidence:[{lat:40,lon:-100,kind:'heard',time:1}]}});assert(calls.includes('fit'),'evidence-only trips can be opened');
assert.equal(markers.at(-1).options.color,'#55df91');assert.match(markers.at(-1).tooltip,/RF received/);
markers.length=0;
context.viewSurveyOnMap({survey_id:9,routes:[],phone:{evidence:[{lat:40,lon:-100,kind:'heard',time:1,channel:92,channel_kind:'hash',location_quality:'approximate',encrypted:true},{lat:40,lon:-100,kind:'no_reply',time:2}]}});
assert.match(markers.at(-1).tooltip,/RF received.*encrypted.*approximate.*channel hash 92/);
assert.doesNotMatch(markers.at(-1).tooltip,/slot 92/,'encrypted channel hashes must not be called local slots');
assert.equal(markers.at(-1).options.fillOpacity,.08,'approximate RF location stays visibly distinct');
assert.match(markers[0].tooltip,/No reply.*inconclusive/,'legacy timeouts render below reception points');

rectangles.length=0;drawOrder.length=0;
const cellTrip={survey_id:10,routes:[],phone:{coverage_cells:[{area_id:'home',id:'0:0',bounds:[[40,-100],[40.01,-99.99]],display_bounds:[[[40,-100],[40.01,-99.99]]],samples:2}],evidence:[{lat:40.005,lon:-99.995,kind:'heard',time:3,channel:0,location_quality:'precise'}]}};
context.viewSurveyOnMap(cellTrip);
assert.equal(rectangles.length,1);assert.equal(rectangles[0].options.interactive,false,'cells cannot capture node clicks');
assert.equal(rectangles[0].options.pane,'surveyReceptionCells');assert.equal(panes.surveyReceptionCells.style.zIndex,'360');assert.equal(panes.surveyReceptionCells.style.pointerEvents,'none');
assert(drawOrder.indexOf('cell')<drawOrder.indexOf('point'),'reception cells render underneath evidence points');
context.viewSurveyOnMap({...cellTrip,phone:{...cellTrip.phone,coverage_cells:[]}});
assert.equal(calls.at(-1),'fit','removing cells updates the signature and map normally');
calls.length=0;context.viewSurveyOnMap({survey_id:11,routes:[],phone:{coverage_cells:cellTrip.phone.coverage_cells}});assert(calls.includes('fit'),'cell-only reports can be opened and fit');

// The primary trip summary is passive; old trace records stay in a collapsed historical section.
const renderSource=html.slice(html.indexOf('function renderSurvey(d)'),html.indexOf('let surveyRead = null;'));
Object.assign(elements,{surveyStart:{style:{}},surveyStop:{style:{}},surveyState:{},surveyLive:{style:{}},surveyHistory:{value:'12',parentElement:{style:{}},innerHTML:''},surveyFitRoute:{}});
context.coverageArea='home';context.surveyElapsed=()=>'1m';vm.runInContext(renderSource,context);
const summary={survey_id:12,area_id:'roaming',started_at:trip.started_at,probe_nodes:['<node>'],routes:[],phone:{names:{2:'old node'},metrics:{received_packets:7,heard_nodes:3,validated_cells:2,precise_fixes:4,relayed_receptions:2,direct_receptions:1,unknown_hops_receptions:4,approximate_covered_receptions:1,unlocated_receptions:1,boundary_ambiguous_receptions:1},coverage_cells:cellTrip.phone.coverage_cells,traces:[{source:1,destination:2,status:'success',channel:0,time:1}]}};
context.renderSurvey({recent:[summary]});
const rendered=elements.surveyLive.innerHTML;
assert.match(rendered,/Reception cells/);assert.match(rendered,/Packets heard/);assert.match(rendered,/Nodes heard/);assert.match(rendered,/Relayed packets/);assert.match(rendered,/Relay path unknown/);
assert.doesNotMatch(rendered,/Destinations tested|Replies \/ requests|Few tests|automatic traceroutes/);
assert.match(rendered,/<details[^>]*><summary>Historical traceroute results/);assert.doesNotMatch(rendered,/<details[^>]*open/);
assert.match(rendered,/They do not validate reception cells/);assert.match(rendered,/does not prove two-way delivery/);assert.match(rendered,/&lt;node>/,'node labels remain escaped');
assert.equal(elements.surveyFitRoute.disabled,false);
console.log('PASS: passive survey cells and RF points are opt-in, correctly layered, hash-aware and distinct from historical traces.');
context.viewSurveyOnMap({survey_id:13,routes:[],phone:{evidence:[{lat:40,lon:-100,kind:'heard',time:1,channel:0,location_quality:'precise',cell_excluded_reason:'before_session'}]}});
assert.match(markers.at(-1).tooltip,/saved reception predates this outing; not used to validate cells/,'legacy pre-session RF is visible without implying cell credit');

// Global coverage keeps travelling receptions distinct from collector-radio signal.
const coverageSource=html.slice(html.indexOf('function coverageColor(s)'),html.indexOf('async function loadCoverage('));
const coverageRects=[],coverageElements={coverageCellFilter:{value:'all'},mapCellCount:{}};
const globalCell={id:'0:0',status:'PROVEN',bounds:[[40,-100],[40.01,-99.99]],current_samples:3,stale_samples:2,hq_current_samples:1,hq_stale_samples:1,nodes:['collector-source'],avg_snr:8,best_snr:9,avg_hops:1,direct_pct:50,last_seen:'2026-01-01T12:00:00Z',mobile_current_samples:2,mobile_stale_samples:1,mobile_receptions:3,mobile_senders:[11,12],mobile_receivers:[1],mobile_avg_snr:-4,mobile_avg_rssi:-110,mobile_last_seen:'2026-01-01T12:00:00Z'};
const coverageContext={meshMap:{},coverageData:{area_id:'home',cells:[globalCell]},coverageArea:'home',mapInteracting:false,mapPopupOpen:false,mapNodeHoverOpen:false,coverageSignature:'',coverageLayer:null,coverageRenderer:{},
 document:{getElementById:id=>coverageElements[id]||null},renderCoverageRegions(){},esc:s=>String(s),fmt:s=>String(s),age:s=>String(s),
 L:{layerGroup:()=>({remove(){},addTo(){}}),rectangle:(bounds,options)=>{const r={bindPopup(popup){this.popup=popup;return this;},addTo(){}};coverageRects.push(r);return r;}}};
vm.createContext(coverageContext);vm.runInContext(coverageSource,coverageContext);coverageContext.renderCoverageLayer();
assert.match(coverageRects[0].popup,/Travelling radio receptions/);assert.match(coverageRects[0].popup,/Senders: 2.*travelling radios: 1/);assert.match(coverageRects[0].popup,/RSSI: -110 dBm.*SNR: -4 dB/);
assert.match(coverageRects[0].popup,/Collector radio observations.*Current: 1 · older: 1.*Avg SNR:<\/b> 8 dB/,'collector signals and counts are not combined with phone readings');
assert.match(coverageRects[0].popup,/does not prove coverage throughout the cell or two-way delivery/);
coverageContext.coverageData.cells=[{...globalCell,mobile_only:true,mobile_avg_snr:null,mobile_avg_rssi:null}];coverageContext.renderCoverageLayer();
assert.doesNotMatch(coverageRects.at(-1).popup,/Collector radio observations/);assert.match(coverageRects.at(-1).popup,/RSSI: --.*SNR: --/,'missing signal does not imply a failed reception');
console.log('PASS: coverage popups separate mobile and collector measurements and label one-way reception limits.');