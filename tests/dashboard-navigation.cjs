const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const base='source/dashboard';
const html=fs.readFileSync(base+'/templates/index.html','utf8');
const refreshSource=fs.readFileSync(base+'/static/refresh-controls.js','utf8');
const sharedSource=fs.readFileSync(base+'/static/recovery-client.js','utf8').split('/* Share only passive dashboard reads.')[1];
const settle=()=>new Promise(resolve=>setImmediate(resolve));
const deferred=()=>{let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no});return {promise,resolve,reject};};
function section(start,end){const a=html.indexOf(start),b=html.indexOf(end,a);assert(a>=0&&b>a,start);return html.slice(a,b);}
class Element{
 constructor(){this.children=[];this.listeners={};this.dataset={};this.hidden=false;this.isConnected=true;this.details=[];}
 append(...items){this.children.push(...items)} prepend(item){this.children.unshift(item)} before(){}
 setAttribute(key,value){this[key]=value}addEventListener(key,fn){this.listeners[key]=fn}
 getClientRects(){return this.hidden?[]:[{}]}querySelectorAll(selector){return selector==='details'?this.details:[]}querySelector(){return null}
}
function harness(){
 const state={page:'overview',now:10000,hidden:false,editing:false,selection:'',dialog:false,online:true,network:[],renders:[],surveys:[],events:[],timers:[],intervals:[],errors:[]};
 const ids=new Map(),panels={};for(const page of ['overview','nodes','map','survey','system','insights','station']){const panel=new Element();panel.getClientRects=()=>state.page===page?[{}]:[];panels[page]=panel;ids.set('dashboard-panel-'+page,panel);}
 const get=id=>{if(!ids.has(id))ids.set(id,new Element());return ids.get(id);};
 const listeners={};
 const document={get hidden(){return state.hidden},readyState:'complete',get activeElement(){return state.editing?{matches:()=>true,closest:()=>null}:null},
  getElementById:get,createElement:()=>new Element(),querySelector:selector=>selector==='dialog[open]'?(state.dialog?{}:null):selector==='.dashboard-panel:not([hidden])'?{id:'dashboard-panel-'+state.page}:null,
  addEventListener:(type,fn)=>{(listeners[type]??=[]).push(fn)}};
 const summary={packets_remote_total:30,nodes_total:2,last_remote_packet:null,nodes:[{node:'example',avg_snr:3,latitude:1,longitude:1}]};
 const noc={records:{},recent:[],system:{}};
 state.read=async path=>path.startsWith('/api/summary')?summary:path.startsWith('/api/noc')?noc:[];
 const window={addEventListener(){},getSelection:()=>({toString:()=>state.selection}),fetch:async path=>{state.network.push(path);const data=await state.read(path);return {ok:true,json:async()=>data};}};
 const context={window,document,navigator:{get onLine(){return state.online}},localStorage:{getItem:()=>null,setItem(){}},location:{href:'https://example.test/',origin:'https://example.test'},URL,AbortSignal,structuredClone,
  Date:class extends Date{static now(){return state.now}},console:{error:(...a)=>state.errors.push(a)},setInterval:fn=>state.intervals.push(fn),setTimeout:(fn,ms)=>state.timers.push({fn,ms}),
  hours:24,nodeRows:[],nocData:null,currentEvents:null,coverageArea:'home',fetch:window.fetch,
  dashboardPanelVisible:id=>!state.hidden&&state.page===id,age:()=>'-',esc:String,fmt:String,nodeType:()=>'',rfQuality:()=>'',distanceFromHome:()=>0,recordCard:()=>'',
  renderNodeTable:()=>state.renders.push('nodes'),renderFurthestHistory:()=>state.renders.push('furthest'),renderFurthestReachedHistory:()=>{},renderRecentNodePanel:()=>state.renders.push('recent'),renderSystemDetail:()=>{},renderSurvey:data=>{state.renders.push('survey');state.surveys.push(data.version)},
  loadMap:async()=>true,loadCoverage:async()=>true};
 vm.createContext(context);vm.runInContext(refreshSource,context);context.RFRefresh=window.RFRefresh;
 vm.runInContext('/* Share only passive dashboard reads.'+sharedSource,context);context.DashboardReads=window.DashboardReads;
 vm.runInContext(section('async function loadNoc(', 'let mobileAccessState='),context);
 vm.runInContext(section('async function loadSummary(', 'let nodeHistoryGeneration'),context);
 vm.runInContext(section('async function loadEvents(', 'async function addEvent('),context);
 vm.runInContext(section('let surveyRead = null;', 'async function surveyAction('),context);
 vm.runInContext(section('const dashboardRefreshes = new Map();',"document.addEventListener('DOMContentLoaded',()=>requestAnimationFrame(()=>{"),context);
 return {state,context,get,panels,fire(type){for(const fn of listeners[type]||[])fn({target:{closest:()=>null}})},tick(){for(const fn of state.intervals)fn()},async timer(){const t=state.timers.shift();assert(t,'waiting timer exists');state.now+=t.ms;t.fn();await settle();}};
}
(async()=>{
 {
  const h=harness();h.state.page='nodes';h.fire('pointerdown');h.fire('pointerup');const before=h.state.now;
  assert.equal(await h.context.refreshDashboard({immediate:true}),true);assert.deepEqual(h.state.renders,['nodes']);assert.equal(h.state.now,before,'explicit navigation renders without waiting 2500ms');assert.equal(h.state.timers.length,0);
 }
 {
  const h=harness(),wait=deferred();h.state.read=path=>path.startsWith('/api/noc')?wait.promise:Promise.resolve({packets_remote_total:3,nodes_total:1,nodes:[]});
  const overview=h.context.refreshDashboard({immediate:true}),duplicate=h.context.refreshDashboard({immediate:true});assert.equal(overview,duplicate,'same page shares its pending refresh');
  assert.deepEqual(h.state.network,['/api/summary?hours=24','/api/noc?hours=24'],'independent overview reads start together');await settle();
  h.state.page='nodes';assert.equal(await h.context.refreshDashboard({immediate:true}),true,'nodes finishes while overview NOC is still pending');assert.deepEqual(h.state.renders,['nodes']);assert.equal(h.state.network.filter(p=>p.startsWith('/api/summary')).length,1,'shared summary is reused across navigation');
  h.get('recoveryNotice').textContent='current-page marker';wait.reject(Error('old NOC failed'));assert.equal(await overview,false);assert.equal(h.get('recoveryNotice').textContent,'current-page marker','old page cannot change current recovery status');
 }
 {
  const h=harness(),wait=deferred();h.state.read=()=>wait.promise;const old=h.context.loadSummary({immediate:true});h.context.hours=48;wait.resolve({packets_remote_total:2,nodes_total:1,nodes:[]});assert.equal(await old,false);assert.equal(h.get('packets').textContent,undefined,'old hours do not paint');
 }
 {
  const h=harness(),wait=deferred();h.state.read=()=>wait.promise;const old=h.context.loadNoc({immediate:true});h.state.page='nodes';wait.resolve({records:{},recent:[],system:{}});assert.equal(await old,false);assert.deepEqual(h.state.renders,[],'hidden-page NOC cannot paint');
 }
 {
  const h=harness();h.state.page='nodes';h.fire('pointerdown');h.fire('pointerup');let done=false;h.context.RFRefresh.ready().then(()=>done=true);await settle();assert.equal(done,false,'passive refresh retains interaction quiet period');for(let i=0;i<10;i++)await h.timer();assert.equal(done,true);assert.equal(h.state.now,12500);
 }
 for(const protectedState of ['editing','selection','dialog']){
  const h=harness();h.state[protectedState]=protectedState==='selection'?'copied text':true;let done=false;h.context.RFRefresh.ready({immediate:true}).then(()=>done=true);await settle();assert.equal(done,false,protectedState+' remains protected even on explicit load');h.state[protectedState]=protectedState==='selection'?'':false;await h.timer();assert.equal(done,true);
 }
 {
  const h=harness();let current=true,done=null;h.state.editing=true;h.context.RFRefresh.ready({visible:()=>current}).then(value=>done=value);await settle();current=false;await h.timer();assert.equal(done,false,'obsolete scopes stop waiting');
 }
 {
  const h=harness();h.state.page='nodes';let calls=0;h.context.RFRefresh.every('nodes',()=>{calls++;return true},1000);h.tick();const bar=h.panels.nodes.children[0],toggle=bar.children[0].children[0];
  toggle.checked=false;toggle.listeners.change();h.state.now+=2000;h.tick();await settle();assert.equal(calls,0,'paused automatic refresh remains paused');
  toggle.checked=true;toggle.listeners.change();h.state.editing=true;h.tick();await settle();assert.equal(calls,0,'editing prevents automatic reads');h.state.editing=false;h.tick();await settle();assert.equal(calls,1);
  h.state.page='overview';h.state.now+=2000;h.tick();await settle();assert.equal(calls,1,'hidden pages do not poll');h.state.page='nodes';h.state.online=false;h.tick();await settle();assert.equal(calls,1,'offline pages do not poll');
 }
 {
  const h=harness();h.state.page='nodes';let calls=0;h.context.RFRefresh.every('nodes',async()=>{await h.context.RFRefresh.ready();calls++;},1000);h.tick();
  const bar=h.panels.nodes.children[0],toggle=bar.children[0].children[0];toggle.checked=false;toggle.listeners.change();h.state.editing=true;bar.children[2].listeners.click();await settle();assert.equal(calls,1,'explicit Refresh still works while automatic refresh is paused');
 }
 {
  const h=harness();h.state.page='nodes';h.fire('pointerdown');h.fire('pointerup');const automatic=h.context.refreshDashboard();await settle();assert.equal(h.state.renders.length,0);assert.equal(h.context.refreshDashboard({immediate:true}),automatic);await h.timer();assert.deepEqual(h.state.renders,['nodes'],'explicit same-page navigation promotes a pending passive render');await automatic;
 }
 {
  const h=harness(),wait=deferred();h.state.page='system';h.state.read=()=>wait.promise;const request=h.context.loadEvents();h.context.hours=48;wait.resolve([{event:'old'}]);assert.equal(await request,false);assert.equal(h.context.currentEvents,null);
 }
 {
  const h=harness(),wait=deferred();h.state.page='survey';h.state.read=()=>wait.promise;const request=h.context.loadSurvey({immediate:true});h.state.page='nodes';wait.resolve({});assert.equal(await request,false);assert.deepEqual(h.state.renders,[]);
 }
 {
  const h=harness(),wait=deferred();h.state.page='survey';h.state.read=()=>wait.promise;h.fire('pointerdown');h.fire('pointerup');
  const passive=h.context.loadSurvey(),navigation=h.context.refreshDashboard({immediate:true});
  assert.equal(h.state.network.length,1,'legacy tab and navigation handlers share one survey read');
  wait.resolve({version:2});assert.equal(await passive,true);assert.equal(await navigation,true);assert.deepEqual(h.state.surveys,[2],'the promoted response paints once');assert.equal(h.state.timers.length,0,'explicit survey navigation skips the click quiet period');
 }
 {
  const h=harness(),old=deferred(),fresh=deferred();h.state.page='survey';let calls=0;h.state.read=()=>++calls===1?old.promise:fresh.promise;
  const first=h.context.loadSurvey({immediate:true});h.context.coverageArea='other-area';const second=h.context.loadSurvey({immediate:true});
  fresh.resolve({version:2});assert.equal(await second,true);old.resolve({version:1});assert.equal(await first,false);assert.deepEqual(h.state.surveys,[2],'older survey response cannot overwrite a newer area');
 }
 console.log('PASS: instant explicit navigation; slow Overview does not block Nodes; parallel/coalesced reads; stale hours and hidden responses ignored; passive editing/selection/dialog/pause/visibility/offline protections retained.');
})().catch(error=>{console.error(error);process.exitCode=1});
