const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const html=fs.readFileSync('source/dashboard/templates/index.html','utf8');
const between=(start,end)=>html.slice(html.indexOf(start),html.indexOf(end,html.indexOf(start)));
const drawerSource=between('let telemetryGeneration =','\nfunction renderTelemetry(')
  + between('async function loadTelemetryTrend(node)','\nlet mapNodeHoverOpen=');
const headingSource=between('function renderTelemetry(d) {','    const detailBadge=')+'\n}';
const settle=()=>new Promise(resolve=>setImmediate(resolve));
class Element {
  constructor(){this.open=false;this.children=[];this.value='';this.defaultValue='';this.textContent='';this.innerHTML='';this.isConnected=true;this.classList={add(){},remove(){}};}
  setAttribute(key,value){this[key]=value;}showModal(){this.open=true;}close(){this.open=false;}
  querySelector(){return this;}focus(){this.focused=true;}scrollIntoView(){this.scrolled=true;}
  prepend(...nodes){this.children.unshift(...nodes);}
}
function harness(){
  const elements=new Map(),pending=[],rendered=[],timers=new Map(),opener=new Element();let nextTimer=0,stopped=0;
  for(const id of ['telemetryDrawer','telemetryBody','telemetryNodeName','telemetryNodeSubtitle','solarState','batteryTrendChart','nodeNotesText','nodeNotesStatus','dashboard-tab-nodes','detailcard'])elements.set(id,new Element());
  const document={activeElement:opener,body:{style:{overflow:'auto'}},createElement(){return new Element();},getElementById(id){return elements.get(id)||elements.get('telemetryBody').children.find(node=>node.id===id)||null;}};
  const context={document,window:{stopFlyoutRequests(){stopped++;}},AbortController,Date,console,encodeURIComponent,batteryTrendChart:null,selectedNode:null,
    matchMedia:()=>({matches:true}),Chart:class{constructor(_canvas,config){this.data=config.data;rendered.push(['chart',config.data]);}destroy(){rendered.push(['destroy']);}},
    setTimeout(fn,ms){const id=++nextTimer;timers.set(id,{fn,ms});return id;},clearTimeout:id=>timers.delete(id),
    fetch(url,options){return new Promise((resolve,reject)=>pending.push({url,options,resolve,reject}));},
    renderTelemetry(data){rendered.push(['telemetry',data]);document.getElementById('telemetryBody').innerHTML='stored:'+data.node.node_id;document.getElementById('telemetryBody').children=[];const note=document.getElementById('nodeNotesText');note.value=note.defaultValue=data.note?.note||'';document.getElementById('solarState').textContent='Loading current trend…';}};
  vm.createContext(context);vm.runInContext(drawerSource,context);
  const respond=(request,data,ok=true)=>request.resolve({ok,json:async()=>data});
  const open=async node=>{const promise=context.openTelemetry(node);const request=pending.at(-1);respond(request,{node:{node_id:node},note:{note:'stored note'}});assert.equal(await promise,true);return request;};
  return {context,document,elements,pending,rendered,timers,respond,open,stops:()=>stopped};
}
async function testEntrypoints(){
  const calls=[],context={openTelemetry:node=>calls.push(node),selectNode(){throw Error('Opening a drawer must not fetch hidden RF history');},n:{node_id:'!11111111'},tr:{},entry:{canonicalId:'!22222222'}};
  vm.createContext(context);
  const row=html.match(/tr\.onclick = \(\) => openTelemetry\(n\.node_id\);/)[0];vm.runInContext(row,context);context.tr.onclick();
  const hq=html.match(/onclick="([^"]+)"\>View [^<]+ details/)[1];vm.runInContext(hq,context);
  const marker=html.match(/marker\.on\('click',([^\n]+)\);/)[1];vm.runInContext('('+marker+')()',context);
  assert.deepEqual(calls,['!11111111',hq.match(/openTelemetry\('([^']+)'\)/)[1],'!22222222']);
  const h=harness(),order=[];await h.open('!33333333');h.document.getElementById('dashboard-tab-nodes').click=()=>order.push('nodes');h.context.selectNode=node=>order.push(node);h.context.viewTelemetryHistory();
  assert.deepEqual(order,['nodes','!33333333'],'explicit RF History still opens the correct node');
  assert.equal(h.document.getElementById('telemetryDrawer').open,false);assert.equal(h.document.body.style.overflow,'auto');
  const timeCalls=[];let shown=false;const time={hours:24,selectedNode:'!44444444',Event:class{},window:{dispatchEvent(){}},refreshDashboard(){},dashboardPanelVisible:()=>shown,document:{getElementById:()=>({open:false})},selectNode:node=>timeCalls.push(node)};
  vm.createContext(time);vm.runInContext(html.match(/function setHours\(h\) \{[\s\S]*?^\}/m)[0],time);
  time.setHours(48);assert.equal(timeCalls.length,0,'hidden Nodes page must not refresh selected RF history');shown=true;time.setHours(72);assert.deepEqual(timeCalls,['!44444444']);
}
async function testCancellation(){
  const h=harness();await h.open('!11111111');
  const oldTrend=h.context.loadTelemetryTrend('!11111111'),oldRequest=h.pending.at(-1);
  const next=h.context.openTelemetry('!22222222');assert.equal(oldRequest.options.signal.aborted,true,'switch aborts old trend');h.respond(h.pending.at(-1),{node:{node_id:'!22222222'}});await next;
  oldRequest.reject(Error('late failure'));assert.equal(await oldTrend,false);assert.equal(h.document.getElementById('solarState').textContent,'Loading current trend…','old error cannot overwrite new node');
  const closing=h.context.loadTelemetryTrend('!22222222'),closedRequest=h.pending.at(-1);h.context.closeTelemetry();assert.equal(closedRequest.options.signal.aborted,true);closedRequest.reject(Error('closed'));assert.equal(await closing,false);
  assert.equal(h.document.body.style.overflow,'auto');
  await h.open('!33333333');const staleSuccess=h.context.loadTelemetryTrend('!33333333'),staleRequest=h.pending.at(-1);
  await h.open('!44444444');h.respond(staleRequest,[{collector_time:'2026-11-23T12:00:00Z',voltage:4}]);assert.equal(await staleSuccess,false);assert.equal(h.rendered.filter(row=>row[0]==='chart').length,0,'old success cannot draw on new canvas');
  const timeout=h.context.loadTelemetryTrend('!44444444'),timedRequest=h.pending.at(-1);const timeoutJob=[...h.timers.values()].at(-1);assert.equal(timeoutJob.ms,15000);timeoutJob.fn();assert.equal(timedRequest.options.signal.aborted,true);timedRequest.reject(Error('deadline'));assert.equal((await timeout).ok,false);assert.match(h.document.getElementById('solarState').textContent,/Trend unavailable/);
  const recovery=h.context.loadTelemetryTrend('!44444444');h.respond(h.pending.at(-1),[{collector_time:'2026-11-23T12:00:00Z',battery_level:90,voltage:4},{collector_time:'2026-11-23T12:15:00Z',battery_level:91,voltage:4.1}]);assert.equal(await recovery,true);assert.match(h.document.getElementById('solarState').textContent,/Charging/);
  h.context.closeTelemetry();assert(h.rendered.some(row=>row[0]==='destroy'),'close destroys retained chart');
}
async function testCanonicalTrend(){
  const h=harness(),opening=h.context.openTelemetry('Test Solar Node');
  h.respond(h.pending.at(-1),{node:{node_id:'!12345678'},note:{note:'stored note'}});assert.equal(await opening,true);
  const trend=h.context.loadTelemetryTrend('!12345678');
  assert.match(h.pending.at(-1).url,/node=!12345678/,'trend uses resolved canonical ID');
  h.respond(h.pending.at(-1),[{collector_time:'2026-11-23T12:00:00Z',battery_level:90,voltage:4}]);
  assert.equal(await trend,true,'long-name selector may resolve to a canonical trend ID');
  assert.equal(h.rendered.filter(row=>row[0]==='chart').length,1);
  assert.match(h.document.getElementById('solarState').textContent,/1 telemetry samples/);
  h.context.closeTelemetry();
}
function testHeadingOwnership(){
  const h=harness();h.context.selectedNode='!oldhistory';vm.runInContext("telemetryNode='!newtarget';",h.context);
  vm.runInContext(headingSource,h.context);
  h.context.renderTelemetry({node:{node_id:'!newtarget'}});
  assert.equal(h.document.getElementById('telemetryNodeName').textContent,'!newtarget','unnamed drawer must not inherit a previously selected RF-history node');
  h.context.renderTelemetry({node:{}});
  assert.equal(h.document.getElementById('telemetryNodeName').textContent,'!newtarget','packet-only fallback uses the active drawer selector');
}
async function testRefreshAndNotes(){
  const h=harness();await h.open('!11111111');const body=h.document.getElementById('telemetryBody'),previous=body.innerHTML,stopCount=h.stops();
  const refresh=h.context.openTelemetry('!11111111');assert.equal(body.innerHTML,previous,'same-node refresh keeps visible details');assert.equal(h.stops(),stopCount,'existing controls remain usable while passive refresh waits');h.pending.at(-1).reject(Error('timeout'));assert.equal((await refresh).ok,false);assert.equal(body.innerHTML,previous);assert.match(h.document.getElementById('telemetryRefreshStatus').textContent,/previous stored details/);
  const note=h.document.getElementById('nodeNotesText');note.value='edited';const count=h.pending.length;assert.equal(await h.context.openTelemetry('!11111111'),false);assert.equal(h.pending.length,count,'unsaved note blocks replacement read');assert.equal(note.value,'edited');
  note.value=note.defaultValue;const during=h.context.openTelemetry('!11111111');note.value='edited while pending';h.respond(h.pending.at(-1),{node:{node_id:'!11111111'},note:{note:'old server text'}});assert.equal(await during,false);assert.equal(note.value,'edited while pending');assert.equal(body.innerHTML,previous);
  const saving=h.context.saveNodeNote(),saveRequest=h.pending.at(-1);assert.equal(JSON.parse(saveRequest.options.body).note,'edited while pending');note.value='newer edit';h.respond(saveRequest,{});await saving;assert.equal(note.defaultValue,'edited while pending','successful save records only the actual submitted text');assert.equal(note.value,'newer edit');assert.match(h.document.getElementById('nodeNotesStatus').textContent,/Newer edits are not saved/);
  h.context.closeTelemetry();const pending=h.context.openTelemetry('!55555555'),request=h.pending.at(-1);h.context.closeTelemetry();assert.equal(request.options.signal.aborted,true);h.respond(request,{node:{node_id:'!55555555'}});assert.equal(await pending,false);assert.equal(h.rendered.filter(row=>row[0]==='telemetry').length,1,'closed drawer cannot render');
}
(async()=>{await testEntrypoints();await testCancellation();await testCanonicalTrend();testHeadingOwnership();await testRefreshAndNotes();await settle();console.log('PASS: drawer-only entrypoints, explicit RF history, visible-window scope, current-node heading fallback, canonical-ID trend resolution, trend cancellation/ownership/deadline/recovery, retained details and note protection');})().catch(error=>{console.error(error);process.exitCode=1;});
