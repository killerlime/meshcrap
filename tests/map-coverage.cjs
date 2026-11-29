const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('source/dashboard/templates/index.html','utf8');
const part=(start,end)=>html.slice(html.indexOf(start),html.indexOf(end,html.indexOf(start)));
const pending=()=>{let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no});return {promise,resolve,reject}};
const settle=()=>new Promise(resolve=>setImmediate(resolve));
class Element{constructor(value=''){this.value=value;this.textContent='';this.innerHTML='';this.style={};this.attrs={};this.checked=true;this.classList={remove(){}};this.events=[]}setAttribute(k,v){this.attrs[k]=v}dispatchEvent(e){this.events.push(e.type)}}
function harness(){
 const ids={};for(const id of ['coverageCellFilter','mapNodeScope','mapNodeSearch','mapCellCount','mapNodeCount','coverageArea','coverageAreaHeading','coverageGridSize','coverageSummary','coverageProgress','coverageNote','dashboard-panel-map','showCoverage','testedCoverageOnly','showAllNodes'])ids[id]=new Element();
 ids.coverageCellFilter.value='observed';ids.mapNodeScope.value='all';ids.coverageArea.value='home';ids.coverageArea.selectedOptions=[{textContent:'Home'}];
 const rectangles=[],markers=[],removed=[],fits=[],centers=[],summaries=[],reads=[],hovers=[],selected=[],details=[],routes=[],panes={};let mapVisible=true,surveyVisible=false;
 const layer=()=>({items:[],addTo(){return this},remove(){this.removed=true},removeLayer(marker){removed.push(marker)}});
 const map={createPane:n=>panes[n]={style:{}},getPane:n=>panes[n],fitBounds:(...args)=>fits.push(args),setView:(...args)=>{centers.push(args);return map},events:{},on(names,callback){for(const name of names.split(' '))this.events[name]=callback;return map}};
 const context={document:{hidden:false,getElementById:id=>ids[id]||null,createElement:()=>new Element()},navigator:{onLine:true},window:{},Event:class{constructor(type){this.type=type}},localStorage:{setItem(){}},console:{error(){}},
  meshMap:map,nodeLayer:layer(),rangeLayer:null,coverageData:null,coverageLayer:null,coverageRegionLayer:null,coverageRenderer:{},coverageSignature:'',coverageArea:'home',mapInteracting:false,mapPopupOpen:false,mapNodeHoverOpen:false,mapViewChosen:false,mapLocatedBounds:[],receiverMapPosition:[0,0],lastMapNodes:null,lastMapFilter:null,selectedSurveyRoute:null,HOME_LAT:0,HOME_LON:0,
  dashboardPanelVisible:which=>which==='map'?mapVisible:which==='survey'?surveyVisible:false,
  cachedMapResponse:path=>{const r=pending();reads.push({path,...r});return r.promise},renderCoverageSummary:data=>summaries.push(data),loadSurvey:async()=>true,
  renderSurveyRoute:data=>routes.push(data),selectNode:id=>selected.push(id),openTelemetry:id=>details.push(id),
  installMapNodeHover:(marker,m,element,name)=>hovers.push({marker,element,name}),esc:x=>String(x??''),fmt:x=>String(x),age:x=>String(x),MeshOfflineMap:{attach:()=>{}},
  L:{layerGroup:layer,canvas:()=>({}),svg:()=>({svg:true}),map:()=>map,polygon:()=>({addTo(){return this}}),marker:()=>({addTo(){return this}}),divIcon:x=>x,
   rectangle:(bounds,options)=>{const r={bounds,options,bindPopup(){return this},addTo(group){group.items.push(this);return this}};rectangles.push(r);return r},
   circleMarker:(position,style)=>{const m={position,style,events:{},element:new Element(),popup:'',bindPopup(text){this.popup=text;return this},addTo(){return this},on(name,fn){this.events[name]=fn;return this},getElement(){return this.element},setLatLng(p){this.position=p},setStyle(s){this.style=s},setPopupContent(text){this.popup=text}};markers.push(m);return m}}
 };
 vm.createContext(context);
 vm.runInContext(part('function focusReceiverMap()','function initMap()')+part('function initMap()','let coverageData=')+part('function renderCoverageRegions(data)','let coverageArea=')+part('function focusCoverageArea()','let surveyData =')+part('function coverageColor(s)','function renderCoverageSummary(d)')+part('function renderCoverageLayer(force=false)','function mapNodeStyle(n)')+part('function mapNodeStyle(n)','const mapResponses=')+part('async function loadMap() {','async function loadEvents()'),context);
 return {context,ids,rectangles,markers,removed,fits,centers,summaries,reads,hovers,selected,details,routes,visibility:(m,s=false)=>{mapVisible=m;surveyVisible=s}};
}
const area=(id='home')=>({area_id:id,name:id==='home'?'Home':'Remote',accent:'#123456',cell_miles:4,bounds:[[10,20],[12,22]],total_cells:4,counts:{PROVEN:1,MARGINAL:1,STALE:1,UNTESTED:1},cells:['PROVEN','MARGINAL','STALE','UNTESTED'].map((status,i)=>({status,bounds:[[i,i],[i+1,i+1]],display_bounds:i===0?[[[0,0],[.5,.5]],[[.5,.5],[1,1]]]:undefined})),regions:[]});
(async()=>{
 {
  const h=harness(),c=h.context,d=area();c.coverageData=d;
  const expected={current:2,observed:3,stale:1,gaps:1,all:4,off:0};
  for(const [mode,n]of Object.entries(expected)){h.ids.coverageCellFilter.value=mode;c.renderCoverageLayer(true);assert.equal(c.coverageLayer.items.length,n+(mode==='current'||mode==='observed'||mode==='all'?1:0),'clipped pieces keep correct rendering');assert.equal(h.ids.mapCellCount.textContent,mode==='off'?'Coverage hidden':n+' / 4 cells shown');assert.equal(d.total_cells,4);assert.equal(d.counts.PROVEN,1);}
  h.ids.coverageCellFilter.value='observed';c.renderCoverageLayer(true);const current=c.coverageLayer;c.renderCoverageLayer(true);assert.equal(c.coverageLayer,current,'unchanged filter avoids rebuilding the grid');
  delete h.ids.coverageCellFilter;h.ids.showCoverage.checked=true;h.ids.testedCoverageOnly.checked=true;c.renderCoverageLayer(true);assert.match(h.ids.mapCellCount.textContent,/3 \/ 4/,'legacy inputs still work');
  c.coverageArea='remote';const oldLayer=c.coverageLayer;c.renderCoverageLayer(true);assert.equal(c.coverageLayer,oldLayer,'wrong-area data cannot render');
 }
 {
  const h=harness(),c=h.context;c.mapViewChosen=true;const old=c.loadCoverage();c.coverageArea='remote';const next=c.loadCoverage();h.reads[0].resolve(area());assert.equal(await old,false);assert.equal(c.coverageData,null);h.reads[1].resolve(area('remote'));assert.equal(await next,true);assert.equal(c.coverageData.area_id,'remote');assert.equal(h.fits.length,0,'periodic coverage reads never fit');
  h.ids.coverageArea.value='home';h.ids.coverageCellFilter.value='off';const select=c.changeCoverageArea();assert.equal(c.coverageData,null);assert.equal(h.ids.coverageSummary.textContent,'');assert.equal(h.ids.coverageAreaHeading.textContent,'Home Coverage');assert.equal(h.ids.coverageCellFilter.value,'observed');assert.equal(h.ids.coverageCellFilter.events[0],'change');h.reads[2].resolve(area());assert.equal(await select,true);assert.equal(h.fits.length,1,'explicit area selection fits after matching success');
  const failure=c.loadCoverage();h.reads[3].reject(Error('unavailable'));assert.equal((await failure).ok,false);assert.equal(c.coverageData.area_id,'home');assert.match(h.ids.mapCellCount.textContent,/previous cells retained/);assert.equal(h.fits.length,1);
  h.ids.coverageArea.value='remote';const failedArea=c.changeCoverageArea();assert.equal(c.coverageData,null);h.reads[4].reject(Error('unavailable'));assert.equal((await failedArea).ok,false);assert.equal(h.ids.mapCellCount.textContent,'Coverage unavailable');assert.equal(h.ids.coverageSummary.textContent,'','failed new area cannot retain previous totals');
  h.visibility(false,true);h.ids.coverageArea.value='home';const surveyArea=c.changeCoverageArea();h.reads[5].resolve(area());await surveyArea;assert.equal(h.fits.length,1,'survey area selection does not move a hidden map');
  h.visibility(false);assert.equal(await c.loadCoverage(),false);assert.equal(h.reads.length,6);
 }
 {
  const h=harness(),c=h.context;h.ids.coverageCellFilter.value='off';const a={map_key:'node:1',node_num:1,node_id:'!00000001',long_name:'Duplicate name',short_name:'EX1',role:'ROUTER',latitude:10,longitude:20},b={...a,map_key:'node:2',node_num:2,node_id:null,role:'CLIENT',latitude:11},site={map_key:'site:7',node_num:null,node_id:null,site_name:'Remote site',latitude:12,longitude:22};
  const first=c.loadMap();h.reads[0].resolve([a,b,site]);assert.equal(await first,true);assert.equal(h.markers.length,3);assert.equal(h.centers.length,1);assert.match(h.ids.mapNodeCount.textContent,/3 \/ 3/);h.markers[1].events.click();assert.equal(h.details.at(-1),'!00000002','duplicate and unnamed nodes use canonical identity');h.markers[2].events.click();assert.equal(h.details.length,1,'site-only marker does not request node details');
  const hover=h.hovers[1].element,marker=h.markers[1];const refresh=c.loadMap();h.reads[1].resolve([{...b,long_name:'Renamed',longitude:23},site,a]);await refresh;assert.equal(h.markers.length,3);assert.equal(h.hovers.length,3,'refresh does not duplicate hover/listeners');assert.equal(h.hovers[1].element,hover);assert.match(hover.innerHTML,/Renamed/);assert.match(marker.popup,/Renamed/);assert.match(marker.element.attrs['aria-label'],/Renamed/);assert.equal(h.centers.length,1,'refresh preserves viewport');assert.equal(h.fits.length,0);assert.deepEqual(Array.from(marker.position),[11,23]);
  const filtered=c.loadMap();h.ids.mapNodeScope.value='infrastructure';h.reads[2].resolve([a,b,site]);await filtered;assert.equal(c.loadMap.markers.size,2,'latest scope wins over scope when request started');assert.match(h.ids.mapNodeCount.textContent,/2 \/ 3/);
  c.mapPopupOpen=true;h.ids.mapNodeScope.value='none';assert.equal(await c.loadMap(),true,'explicit filter applies even while a popup is open');assert.equal(c.loadMap.markers.size,0);assert.equal(h.reads.length,3,'hiding nodes does not fetch');c.mapPopupOpen=false;
  h.ids.mapNodeScope.value='all';h.ids.mapNodeSearch.value='!00000001';const search=c.loadMap();h.reads[3].resolve([a,b,site]);await search;assert.equal(c.loadMap.markers.size,1);assert.match(h.ids.mapNodeCount.textContent,/1 \/ 3/);
  const failure=c.loadMap();h.reads[4].reject(Error('unavailable'));assert.equal((await failure).ok,false);assert.equal(c.loadMap.markers.size,1);assert.match(h.ids.mapNodeCount.textContent,/previous nodes retained/);
  const hidden=c.loadMap();h.visibility(false);h.reads[5].resolve([]);assert.equal(await hidden,false);assert.equal(c.loadMap.markers.size,1,'hidden response cannot clear markers');c.navigator.onLine=false;assert.equal(await c.loadMap(),false);assert.equal(h.reads.length,6);
 }
 for(const first of ['nodes','coverage']){
  const h=harness(),c=h.context;c.meshMap=null;c.coverageArea='remote';
  const nodes=c.loadMap(),coverage=c.loadCoverage();
  const nodeRead=h.reads.find(r=>r.path==='/api/map'),areaRead=h.reads.find(r=>r.path.includes('/api/coverage'));
  if(first==='nodes'){nodeRead.resolve([]);await nodes;assert.equal(h.fits.length,0);assert.equal(c.mapViewChosen,false,'node response must wait for the saved visible grid before choosing a view');areaRead.resolve(area('remote'));await coverage;}
  else{areaRead.resolve(area('remote'));await coverage;nodeRead.resolve([]);await nodes;}
  assert.equal(h.fits.length,1,first+' completion first: saved coverage area fits once');assert.deepEqual(JSON.parse(JSON.stringify(h.fits[0][0])),area('remote').bounds);assert.equal(h.centers.length,1,'only the neutral initialization view precedes selected-area fit');
  const refreshNodes=c.loadMap(),refreshArea=c.loadCoverage();h.reads[2].resolve([]);h.reads[3].resolve(area('remote'));await Promise.all([refreshNodes,refreshArea]);assert.equal(h.fits.length,1,'refresh never refits the saved area');assert.equal(h.centers.length,1,'refresh never recenters receiver');
 }
 {
  const h=harness(),c=h.context;c.meshMap=null;c.coverageArea='remote';h.ids.coverageCellFilter.value='off';
  const nodes=c.loadMap(),coverage=c.loadCoverage();h.reads[0].resolve([]);h.reads[1].resolve(area('remote'));await Promise.all([nodes,coverage]);assert.equal(h.fits.length,0,'grid-off initialization does not fit coverage');assert.equal(h.centers.length,2,'grid-off initialization centers receiver');
 }
 {
  const h=harness(),c=h.context;c.meshMap=null;c.coverageArea='remote';
  const coverage=c.loadCoverage();h.reads[0].resolve(area('remote'));await coverage;assert.equal(c.mapViewChosen,false,'coverage before map initialization cannot claim a viewport');
  const nodes=c.loadMap();h.reads[1].resolve([]);await nodes;assert.equal(h.fits.length,1,'map initialization uses already loaded selected-area bounds');
 }
 for(const event of ['movestart','zoomstart','dragstart']){
  const h=harness(),c=h.context;c.meshMap=null;c.coverageArea='remote';const nodes=c.loadMap(),coverage=c.loadCoverage();
  c.meshMap.events[event]();c.meshMap.events.moveend();h.reads[0].resolve([]);h.reads[1].resolve(area('remote'));await Promise.all([nodes,coverage]);assert.equal(h.fits.length,0,event+': user view wins over late initial responses');assert.equal(c.mapViewChosen,true);
 }
 console.log('PASS: map coverage filters/totals, clipping, current-area races, saved-area initialization in both read orders, explicit fit, user view/refresh preservation, errors, stable markers, canonical selection, hover content and visibility.');
})().catch(e=>{console.error(e);process.exitCode=1});
