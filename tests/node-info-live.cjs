const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('source/dashboard/static/node-info-live.js','utf8').replaceAll('@@NODE_PREFIX@@','MY');
class Element{
 constructor(){this.dataset={};this.children=[];this.textContent='';this.open=false;this.value='';}
 append(...nodes){this.children.push(...nodes);}prepend(...nodes){this.children.unshift(...nodes);}
 querySelector(selector){return selector==='strong'?this.children[1]:null;}
 querySelectorAll(){return this.children.filter(n=>n.dataset.metricField);}
}
function harness(){
 const elements=new Map();for(const id of ['telemetryDrawer','telemetryNodeName','telemetryNodeSubtitle','nodeNotesText','detailname'])elements.set(id,new Element());
 const card=new Element();card.dataset.nodeInfoIdentity='!00000001';let fetches=[],timers=[],visible='nodes',paused=false,rendered=0,summary=0;
 const document={hidden:false,readyState:'complete',getElementById:id=>elements.get(id),querySelectorAll:()=>[card],createElement:()=>new Element(),addEventListener(){}};
 const window={RFRefresh:{paused:()=>paused,allowed:()=>!paused},addEventListener(){}};
 const context={window,document,navigator:{onLine:true},AbortSignal,Date,Map,JSON,Number,Promise,console,
  nodeRows:[{node_id:'!00000001',from_num:1,node:'First',long_name:'First',short_name:'ONE',is_meshcrap:false}],
  mapResponses:new Map([['/api/map',{}]]),lastMapNodes:{},selectedNode:'!00000001',
  nodeType:()=> 'client',dashboardPanelVisible:id=>id===visible,renderNodeTable(){rendered++;},
  loadSummary:async()=>{summary++;return true;},loadMap:async()=>true,
  setTimeout(fn,ms){timers.push({fn,ms});return timers.length;},clearTimeout(){},
  fetch:async(url,options)=>{fetches.push({url,options});return {ok:true,json:async()=>({cursor:1,nodes:[]})};}};
 vm.createContext(context);vm.runInContext(source,context);
 return {context,document,window,elements,card,fetches,timers,scope:value=>visible=value,pause:value=>paused=value,rendered:()=>rendered,summary:()=>summary};
}
const update={node_id:'!00000001',node_num:1,long_name:'Renamed',short_name:'MY1',hw_model:'RAK4631',role:'ROUTER',node_updated_at:'2026-12-14T04:00:00Z',event_id:1};
(async()=>{
 const h=harness();h.elements.get('telemetryDrawer').open=true;h.elements.get('nodeNotesText').value='unsaved note';
 h.window.NodeInfoLive.rememberDetails({node_id:update.node_id,site_name:'Installed site',site_hardware:'Operator hardware'});
 h.window.NodeInfoLive.accept([update]);
 assert.equal(h.context.nodeRows[0].node,'Renamed');assert.equal(h.context.nodeRows[0].role,'ROUTER');assert.equal(h.context.nodeRows[0].is_meshcrap,true);
 assert.equal(h.elements.get('telemetryNodeName').textContent,'Installed site');assert.match(h.elements.get('telemetryNodeSubtitle').textContent,/Operator hardware.*ROUTER/);
 assert.equal(h.elements.get('nodeNotesText').value,'unsaved note');assert.equal(h.card.children.find(n=>n.dataset.metricField==='Long name').children[1].textContent,'Renamed');
 assert.equal(h.context.mapResponses.has('/api/map'),false);assert.equal(h.context.lastMapNodes,null);
 h.window.NodeInfoLive.accept([{...update,event_id:0,long_name:'Stale'}]);assert.equal(h.context.nodeRows[0].node,'Renamed');
 const cached={node_id:update.node_id,long_name:'Cached'};h.window.NodeInfoLive.decorateNode(cached);assert.equal(cached.long_name,'Renamed');
 h.document.hidden=true;await h.window.NodeInfoLive.check();assert.equal(h.fetches.length,0);
 h.document.hidden=false;h.pause(true);await h.window.NodeInfoLive.check();assert.equal(h.fetches.length,0);
 h.pause(false);await h.window.NodeInfoLive.check();assert.equal(h.fetches.length,1);assert.match(h.fetches[0].url,/^\/api\/node-info\/updates/);assert.equal(h.fetches[0].options.cache,'no-store');assert.equal(h.rendered(),1);
 h.context.fetch=async()=>{throw Error('offline');};await h.window.NodeInfoLive.check();assert.equal(h.timers.at(-1).ms,2000);await h.window.NodeInfoLive.check();assert.equal(h.timers.at(-1).ms,4000);
 const other=harness();let release,calls=0;other.context.fetch=()=>{calls++;return new Promise(resolve=>release=resolve);};
 const first=other.window.NodeInfoLive.check();await other.window.NodeInfoLive.check();assert.equal(calls,1,'no overlapping metadata reads');release({ok:true,json:async()=>({cursor:2,nodes:[]})});await first;
 const fresh=harness();fresh.context.fetch=async()=>({ok:true,json:async()=>({cursor:3,nodes:[{...update,node_id:'!00000002',node_num:2,event_id:3}]})});await fresh.window.NodeInfoLive.check();assert.equal(fresh.summary(),1,'new discoveries refresh the visible node list');
 console.log('PASS: immediate identity rows and flyout updates, unsaved notes/site overrides preserved, stale reads cannot undo metadata, map cache invalidation, hidden/paused reads stop, retries back off, requests coalesce, new discoveries refresh visible list; no radio operations');
})().catch(e=>{console.error(e);process.exitCode=1;});
