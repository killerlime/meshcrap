const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('source/dashboard/templates/index.html','utf8');
const source=html.slice(html.indexOf('let surveyRouteLayer='),html.indexOf('function renderSurvey(d)'));
const events={},calls=[],toggle={checked:false,dispatchEvent(){events['dashboard:map-layers']();}},status={};
const map={invalidateSize:()=>calls.push('size'),fitBounds:()=>calls.push('fit')};
const layer=()=>({remove:()=>calls.push('remove'),addTo:()=>calls.push('add')});
const context={document:{getElementById:id=>id==='showSurveyRoute'?toggle:id==='mapTripStatus'?status:id==='dashboard-tab-map'?{click:()=>calls.push('open-map')}:null},
 window:{addEventListener:(event,fn)=>events[event]=fn},meshMap:null,mapInteracting:false,mapPopupOpen:false,mapNodeHoverOpen:false,mapViewChosen:false,
 L:{layerGroup:layer,polyline:()=>({addTo(){}}),circleMarker:()=>({addTo(){},bindTooltip(){return this;}}),latLngBounds:p=>p},
 loadSurvey:()=>calls.push('load-surveys'),requestAnimationFrame:fn=>fn(),Event:class{},esc:s=>s};
context.initMap=()=>{context.meshMap=map;calls.push('init');};vm.createContext(context);vm.runInContext(source,context);
const trip={survey_id:7,started_at:'2026-01-01T12:00:00Z',routes:[{segments:[[[40,-100],[40.1,-100.1]]]}]};
context.renderSurveyRoute(trip);assert.equal(calls.length,0,'trip data alone must not enable its overlay');assert.match(status.textContent,/hidden/);
context.viewSurveyOnMap(trip);assert.equal(toggle.checked,true);assert.deepEqual(calls,['open-map','init','add','size','fit']);assert.equal(context.mapViewChosen,true);assert.match(status.textContent,/Survey 7/);
toggle.checked=false;events['dashboard:map-layers']();assert.equal(calls.at(-1),'remove','turning the layer off removes previous trip evidence');
context.renderSurveyRoute(null);toggle.checked=true;events['dashboard:map-layers']();assert.equal(calls.at(-1),'load-surveys','enabling an unloaded trip requests only saved survey data');
calls.length=0;context.viewSurveyOnMap({survey_id:8,routes:[],phone:{evidence:[{lat:40,lon:-100,kind:'heard',time:1}]}});assert(calls.includes('fit'),'evidence-only trips can be opened');
console.log('PASS: trip layers are opt-in, labeled and removable; View trip opens the visible map and fits recorded evidence.');
