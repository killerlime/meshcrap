const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(process.argv[2]||'source/dashboard/static/refresh-controls.js','utf8');
const settle=()=>new Promise(r=>setImmediate(r));
const mobileScope=source.match(/mobile:'([^']+)'/)?.[1]||'system';
class Element{
 constructor(){this.hidden=false;this.isConnected=true;this.dataset={};this.listeners={};this.children=[];this.details=[];}
 getClientRects(){return this.hidden?[]:[{}]}
 append(...n){this.children.push(...n)} prepend(n){this.children.unshift(n)} before(){}
 setAttribute(k,v){this[k]=v} addEventListener(k,fn){this.listeners[k]=fn}
 querySelectorAll(selector){return selector==='details'?this.details:[]}
 querySelector(){return null}
}
function harness(){
 const state={now:10000,online:true,selection:'',active:null},saved=new Map([['rf-refresh:overview',JSON.stringify({pace:4})]]),events={},windowEvents={},errors=[];
 const panels={overview:new Element(),nodes:new Element(),system:new Element()};panels.nodes.hidden=panels.system.hidden=true;if(!panels[mobileScope]){panels[mobileScope]=new Element();panels[mobileScope].hidden=true;}
 const document={hidden:false,get activeElement(){return state.active},getElementById:id=>panels[id.replace('dashboard-panel-','')]||null,querySelector:()=>null,createElement:()=>new Element(),addEventListener:(e,f)=>events[e]=f};
 const window={getSelection:()=>({toString:()=>state.selection}),addEventListener:(e,f)=>windowEvents[e]=f};
 const context={window,document,navigator:{get onLine(){return state.online}},localStorage:{getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,v)},Date:class extends Date{static now(){return state.now}},console:{error:(...args)=>errors.push(args)},setInterval:f=>{state.tick=f},setTimeout};
 vm.runInNewContext(source,context);
 return {state,saved,events,windowEvents,errors,panels,document,window,refresh:window.RFRefresh,tick:()=>state.tick(),advance:n=>state.now+=n};
}
(async()=>{
 {
  const h=harness();let calls=0,release;
  h.refresh.every('overview',async()=>{await h.refresh.ready();calls++;},1000);
  h.refresh.every('nodes',async()=>{throw Error('Hidden page must not run');},1000);
  h.tick();h.advance(1001);h.tick();await settle();assert.equal(calls,1);
  const bar=h.panels.overview.children[0],toggle=bar.children[0].children[0],manual=bar.children[2];
  assert.equal(bar.children.length,3);assert.equal(h.events.pointermove,undefined);
  toggle.checked=false;toggle.listeners.change();h.advance(2000);h.tick();assert.equal(calls,1);assert.equal(bar.dataset.state,'yellow');
  h.state.active={matches:()=>true,closest:()=>null};
  manual.listeners.click();await settle();assert.equal(calls,2);assert.match(bar.children[1].textContent,/Paused/);h.state.active=null;
  assert.deepEqual(JSON.parse(h.saved.get('rf-refresh:overview')),{paused:true});
  toggle.checked=true;toggle.listeners.change();h.tick();await settle();assert.equal(calls,3);
  h.state.active={matches:()=>true,closest:()=>null};h.advance(2000);h.tick();assert.equal(calls,3);h.state.active=null;
  h.state.selection='copied text';h.tick();assert.equal(calls,3);h.state.selection='';h.tick();await settle();assert.equal(calls,4);
  h.state.online=false;h.advance(2000);h.tick();assert.equal(calls,4);assert.equal(bar.dataset.state,'red');h.state.online=true;
  h.advance(1001);h.tick();await settle();assert.equal(calls,5);
  let pendingCalls=0;h.refresh.every('overview',()=>{pendingCalls++;return new Promise(r=>release=r)},1000);h.advance(2000);h.tick();h.advance(2000);h.tick();assert.equal(pendingCalls,1);release();await settle();
  h.document.hidden=true;h.advance(20000);h.tick();assert.equal(pendingCalls,1);
 }
 {
  const h=harness();h.panels.overview.hidden=true;h.panels[mobileScope].hidden=false;let calls=0,release;
  const load=()=>{calls++;return calls===1?new Promise(r=>release=r):undefined;};
  h.refresh.every('mobile',load,30000);h.refresh.every('mobile',load,30000);h.tick();
  h.refresh.request('mobile');h.tick();assert.equal(calls,1,'alias refresh starts promptly, with no duplicate registration');
  h.refresh.request('mobile');release();await settle();h.tick();await settle();assert.equal(calls,2,'refresh requested during an active job is retained');
  h.tick();assert.equal(calls,2,'retained request runs only once');
  const bar=h.panels[mobileScope].children[0],toggle=bar.children[0].children[0];
  assert.equal(h.refresh.allowed('mobile'),true);toggle.checked=false;toggle.listeners.change();assert.equal(h.refresh.allowed('mobile'),false,'aliases use the visible group pause state');
 }
 {
  const h=harness();let fail=true;
  h.refresh.every('overview',async()=>{if(fail)throw Error('One endpoint unavailable');},1000);
  h.refresh.every('overview',async()=>{},1000);
  h.advance(1001);h.tick();await settle();
  const bar=h.panels.overview.children[0];assert.equal(bar.dataset.state,'red');assert.equal(h.errors.length,1);
  assert.match(bar.children[1].textContent,/Update failed/,'successful sibling must not hide a partial failure');
  fail=false;h.advance(1001);h.tick();await settle();assert.equal(bar.dataset.state,'green');
 }
 {
  const h=harness();h.refresh.every('overview',async()=>({ok:false}),1000);
  h.advance(1001);h.tick();await settle();assert.equal(h.panels.overview.children[0].dataset.state,'red','partial page result must not claim a successful refresh');
 }
 {
  const h=harness();let release;
  const old={id:'held-details',open:true};h.panels.overview.details=[old];
  h.refresh.every('overview',()=>new Promise(r=>release=r),1000);
  h.advance(1001);h.tick();old.open=false;release();await settle();assert.equal(old.open,false,'user collapse during a request must stay collapsed');
  old.open=true;h.advance(1001);h.tick();old.open=false;
  const replacement={id:'held-details',open:true};h.panels.overview.details=[replacement];release();await settle();assert.equal(replacement.open,false,'replaced details preserve latest user state, not a stale pre-request snapshot');
 }
 {
  const h=harness();let calls=0;h.window.frameElement=new Element();h.window.frameElement.hidden=true;
  h.refresh.every('overview',()=>{calls++;return false},1000);h.advance(1001);h.tick();assert.equal(calls,0,'hidden embedded page must not poll');
  h.window.frameElement.hidden=false;h.tick();await settle();assert.equal(calls,1);assert.equal(h.panels.overview.children[0].children[1].textContent,'Automatic','skipped loads do not claim a successful update');
 }
 {
  const h=harness();h.panels.overview.hidden=true;h.panels.nodes.hidden=false;let calls=0;
  const search={value:'Example',closest:()=>null,matches:selector=>![...selector.matchAll(/:not\(\[type=(\w+)\]\)/g)].some(([,type])=>type==='search')};
  h.state.active=search;h.refresh.every('nodes',()=>{calls++;},1000);
  h.events.input({target:{closest:()=>null}});h.advance(1001);h.tick();await settle();assert.equal(calls,0,'typing a search retains the interaction quiet period');
  h.advance(1500);h.tick();await settle();assert.equal(calls,1,'a focused idle search must not freeze node updates forever');assert.equal(search.value,'Example','refresh does not change the search value');
 }
 {
  const h=harness();let calls=0,release;
  h.refresh.every('nodes',()=>{calls++;return calls===1?new Promise(r=>release=r):true;},30000);
  h.tick();h.panels.overview.hidden=true;h.panels.nodes.hidden=false;h.refresh.request('nodes');h.tick();assert.equal(calls,1,'explicit page refresh starts without waiting for the polling interval');
  h.panels.nodes.hidden=true;h.tick();h.panels.nodes.hidden=false;h.tick();assert.equal(calls,1,'reopening a busy page does not overlap reads');
  release();await settle();h.tick();await settle();assert.equal(calls,2,'reopening during an old request retains one fresh follow-up');h.tick();assert.equal(calls,2);
 }
 {
  const h=harness();let calls=0;const load=()=>{calls++;return true;};h.refresh.every('nodes',load,30000);
  h.panels.overview.hidden=true;h.panels.nodes.hidden=false;load();await settle();h.tick();await settle();
  assert.equal(calls,1,'a fast explicit page-open load is not duplicated by the following scheduler tick');
  h.panels.nodes.hidden=true;h.tick();h.panels.nodes.hidden=false;load();await settle();h.tick();await settle();
  assert.equal(calls,2,'a completed explicit reopen is not repeated merely because visibility changed');
 }
 console.log('PASS: compact controls, pause/alias persistence, manual refresh, visibility/offline/interaction gating, no overlap or duplicate registration, retained requests, honest partial failures, and details state preservation.');
})().catch(error=>{console.error(error);process.exitCode=1});
