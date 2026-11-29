const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
const deferred=()=>{let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});return {promise,resolve,reject};};
function queues(){const reads=[];return {reads,read:path=>{const pending=deferred();reads.push({path,...pending});return pending.promise;}};}
class Element{
 constructor(){this.children=[];this.attributes={};this.listeners={};this.style={};this.textContent='';}
 append(...items){this.children.push(...items)} replaceChildren(...items){this.children=items}
 setAttribute(key,value){this.attributes[key]=value} addEventListener(key,callback){this.listeners[key]=callback}
}
(async()=>{
 {
  const source=fs.readFileSync('source/dashboard/static/graphs.js','utf8'),queue=queues(),renders=[],annotations=[];
  let hours=24;
  const context={panel:{hidden:false},document:{hidden:false},navigator:{onLine:true},mode:{value:'ALL'},group:{value:'all'},status:{},Promise,AbortSignal,
   window:{getDashboardHours:()=>hours,DashboardReads:{json:queue.read},LnaSwitches:{update:value=>annotations.push(value)}},
   fetch:async path=>({ok:true,json:()=>queue.read(path)}),render:data=>renders.push(data)};
  vm.createContext(context);vm.runInContext('let inFlight=null;'+source.slice(source.indexOf('  function selectedPath()'),source.indexOf('  const loadFromControl=')),context);
  const first=context.load();assert.equal(context.load(),first,'repeated graph opens share one in-flight job');await settle();
  assert.deepEqual(queue.reads.map(r=>r.path),['/api/rf-health-hourly?hours=24','/api/lna-experiment']);
  queue.reads[0].resolve({hours:24});await settle();
  hours=48;context.mode.value='CLIENT';context.load();queue.reads[1].resolve({transitions:['obsolete']});await settle();
  assert.equal(renders.length,0,'stale graph data is discarded even when annotations finish later');
  assert.equal(annotations.length,0,'stale annotations must also be discarded');
  assert.equal(queue.reads[2].path,'/api/rf-health-hourly?hours=48&device_mode=CLIENT');
  queue.reads[2].resolve({hours:48});queue.reads[3].resolve({transitions:['current']});assert.equal(await first,true);
  assert.deepEqual(renders,[{hours:48}]);assert.deepEqual(annotations,[['current']]);assert.equal(queue.reads.length,4,'identical opens must not schedule an extra read');
  const hidden=context.load();await settle();context.panel.hidden=true;queue.reads[4].resolve({hours:48});queue.reads[5].resolve({transitions:[]});assert.equal(await hidden,false);assert.equal(renders.length,1,'hidden graph pages cannot commit');
  context.panel.hidden=false;const failure=context.load();const rejected=assert.rejects(failure,/unavailable/);await settle();queue.reads[6].reject(Error('unavailable'));queue.reads[7].resolve({transitions:[]});await rejected;assert.match(context.status.textContent,/Previous graphs/);
  context.navigator.onLine=false;assert.equal(await context.load(),false);assert.equal(queue.reads.length,8,'offline graph page must not fetch');
 }
 {
  const source=fs.readFileSync('source/dashboard/static/node-map.js','utf8'),queue=queues(),created=[],removed=[],view=[],fits=[],invalidations=[];
  const el=(tag,text)=>Object.assign(new Element(),{tag,textContent:text||''});
  const map={setView:(...args)=>view.push(args),fitBounds:(...args)=>fits.push(args),invalidateSize:options=>invalidations.push(options)};
  const layer={addTo:()=>layer,removeLayer:marker=>removed.push(marker)};
  const context={panel:{hidden:false},document:{hidden:false},navigator:{onLine:true},canvas:{},focus:new Element(),fit:new Element(),home:new Element(),heading:{},hint:{},body:new Element(),status:{},Promise,AbortSignal,el,
   window:{DashboardReads:{json:queue.read}},MeshOfflineMap:{attach:()=>{}},
   L:{map:()=>map,svg:()=>({}),layerGroup:()=>layer,circleMarker:(position,options)=>{const marker={position,options:{...options},events:{},path:new Element(),addTo:()=>marker,bindTooltip:text=>{marker.tooltip=text},setTooltipContent:text=>{marker.tooltip=text},on:(name,fn)=>marker.events[name]=fn,getElement:()=>marker.path,setLatLng:p=>marker.position=p,setStyle:style=>Object.assign(marker.options,style)};created.push(marker);return marker;}}};
  vm.createContext(context);vm.runInContext(source.slice(source.indexOf('  let map=null'),source.indexOf('  fit.addEventListener')).replaceAll('@@HOME_LAT@@','0').replaceAll('@@HOME_LON@@','0'),context);
  vm.runInContext(source.slice(source.indexOf('  fit.addEventListener'),source.indexOf('  tab.addEventListener')).replaceAll('@@HOME_LAT@@','0').replaceAll('@@HOME_LON@@','0'),context);
  const node={node_id:'!00000001',long_name:'Example node',latitude:10,longitude:20,last_observed:'2026-01-01T00:00:00Z'};
  const first=context.load();assert.equal(context.load(),first);assert.equal(queue.reads.length,1);queue.reads[0].resolve([node]);assert.equal(await first,true);assert.equal(created.length,1);assert.equal(fits.length,1);
  const marker=created[0],path=marker.path;marker.events.click();assert.equal(context.heading.textContent,'Example node');assert.equal(marker.options.radius,10);
  const update=context.load();queue.reads[1].resolve([{...node,long_name:'Updated example',longitude:21}]);assert.equal(await update,true);
  assert.equal(created.length,1,'changed metadata updates the existing marker, preserving focused DOM');assert.equal(removed.length,0);assert.equal(marker.path,path);assert.equal(marker.options.radius,10,'selected marker remains selected');assert.equal(context.heading.textContent,'Updated example');assert.deepEqual(Array.from(marker.position),[10,21]);assert.equal(fits.length,1,'refresh must not refit the viewport');assert.equal(view.length,1);assert(invalidations.every(value=>value.pan===false),'size updates must not pan');
  marker.path.listeners.keydown({key:'Enter',preventDefault(){}});assert.equal(context.heading.textContent,'Updated example','keyboard handler uses current node data');
  const hidden=context.load();context.document.hidden=true;queue.reads[2].resolve([]);assert.equal(await hidden,false);assert.equal(removed.length,0,'background response must not clear the map');
  context.document.hidden=false;const failure=context.load();const rejected=assert.rejects(failure,/unavailable/);queue.reads[3].reject(Error('unavailable'));await rejected;assert.match(context.status.textContent,/Previous nodes/);assert.equal(created.length,1);
  context.navigator.onLine=false;assert.equal(await context.load(),false);assert.equal(queue.reads.length,4,'offline map must not fetch');
  context.navigator.onLine=true;const empty=context.load();queue.reads[4].resolve([]);await empty;assert.equal(context.focus.disabled,true);assert.equal(removed.length,1,'removed nodes are cleared without creating replacements');
  const north={map_key:'site:1',node_id:null,node_num:null,site_name:'North site',latitude:12,longitude:22},south={map_key:'site:2',node_id:null,node_num:null,site_name:'South site',latitude:13,longitude:23};
  const mixed=context.load();queue.reads[5].resolve([{...node,node_num:1,map_key:'node:1'},north,south]);await mixed;
  assert.equal(created.length,4,'two configured sites and one node each get their own marker');
  const northMarker=created[2],southMarker=created[3];southMarker.events.click();assert.equal(context.heading.textContent,'South site');assert.equal(southMarker.options.radius,10);assert.equal(northMarker.options.radius,6);
  const refresh=context.load();queue.reads[6].resolve([{...south,site_name:'Renamed south',longitude:24},north,{...node,node_num:1,map_key:'node:1',node_id:null}]);await refresh;
  assert.equal(created.length,4,'renaming/reordering sites and missing node IDs preserve stable identities');assert.equal(context.heading.textContent,'Renamed south');assert.equal(southMarker.options.radius,10);assert.equal(northMarker.options.radius,6);assert.deepEqual(Array.from(southMarker.position),[13,24]);
  context.focus.listeners.click();assert.deepEqual(Array.from(view.at(-1)[0]),[13,24]);assert.equal(view.at(-1)[1],13,'zoom-to-selected targets the selected site after refresh');
  const removeSite=context.load();queue.reads[7].resolve([north,{...node,node_num:1,map_key:'node:1'}]);await removeSite;
  assert.equal(context.focus.disabled,true);assert.equal(removed.at(-1),southMarker,'removing the selected site leaves other site and node markers intact');
 }
 console.log('PASS: graph filter/window freshness, annotation race, shared in-flight reads, propagated failures, hidden/offline suppression, stable map markers, selection and viewport.');
})().catch(error=>{console.error(error);process.exitCode=1});
