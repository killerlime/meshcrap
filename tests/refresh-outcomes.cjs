const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const logs=[];
const staticRoot=process.argv[2]||'source/dashboard/static';
const quiet={error:(...args)=>logs.push(args)};
function evaluate(source,start,end,context,declarations=''){
 const begin=source.indexOf(start);assert(begin>=0,'test loader exists');const stop=source.indexOf(end,begin);assert(stop>begin,'test loader boundary exists');
 vm.createContext(context);vm.runInContext(declarations+source.slice(begin,stop),context);return context;
}
function overview(){
 const source=fs.readFileSync(staticRoot+'/overview-focus.js','utf8'),state={hours:24,calls:0,failed:false,ready:()=>{}};
 const item=()=>({value:{},note:{},label:{textContent:'Example'},button:{removeAttribute(){},setAttribute(){}}});
 const context={overview:{hidden:false},document:{hidden:false},selectedHours:()=>state.hours,Date,
  metrics:Array.from({length:4},item),trend:{classList:{toggle(){}}},trendTitle:{},trendText:{},briefing:{setAttribute(){}},stamp:{},
  count:String,windowLabel:String,windowWords:String,
  DashboardReads:{json:async()=>{state.calls++;if(state.failed)throw Error('unavailable');return {current:{packets:10,nodes:2,direct:4,unknown_hops:1,observed_pct:100},previous:{packets:2,observed_pct:100}};}},
  RFRefresh:{ready:async options=>{state.ready(options);return options?.visible?options.visible():true;}}};
 evaluate(source,'    async function loadBriefing(','    window.addEventListener(\'dashboard:time-window\', () => {save',context,'let busy=false,pending=false,pendingImmediate=false,briefingRequest=null,lastHours=null,loadedAt=0;');
 return {context,state};
}
function insights(){
 const source=fs.readFileSync(staticRoot+'/insights.js','utf8'),state={hours:24,calls:0,failInsights:false,failCoverage:false,ready:()=>{}};
 const context={panel:{hidden:false,setAttribute(){},querySelectorAll:()=>[],classList:{add(){}}},document:{hidden:false},window:{getDashboardHours:()=>state.hours},refresh:{},status:{},blocks:{mesh:{}},
  clear:()=>({append(){}}),el:()=>({}),windowName:String,console:quiet,
  get:async path=>{state.calls++;if(path.startsWith('/api/insights')&&state.failInsights||path==='/api/coverage'&&state.failCoverage)throw Error('unavailable');return {};},RFRefresh:{ready:async options=>{state.ready(options);return options?.visible?options.visible():true;}},
  renderMesh(){},renderAdvice(){},renderVoices(){},renderDiary(){},renderCoverage(){}};
 evaluate(source,'  async function load(immediate=false){','  refresh.addEventListener(\'click\',',context,'let busy=false,pending=false,pendingImmediate=false,insightsRequest=null,loadedHours=null;');
 return {context,state};
}
function hourly(){
 const source=fs.readFileSync('source/dashboard/static/rf-health-hourly.js','utf8'),state={hours:24,calls:0,renders:0,failed:false,shown:true,ready:()=>{}};
 const note={},context={document:{hidden:false,getElementById:()=>note},dashboardPanelVisible:()=>state.shown,window:{getDashboardHours:()=>state.hours},console:quiet,
  DashboardReads:{json:async()=>{state.calls++;if(state.failed)throw Error('unavailable');return {};}},RFRefresh:{ready:async options=>{state.ready(options);return options?.visible?options.visible():true;}},render:()=>state.renders++};
 evaluate(source,'  async function load() {','  window.loadRfHealthHourly = load;',context,'let loading=false,pending=false;');
 return {context,state,note};
}
const widgetRoot=staticRoot;
function weather(){
 const source=fs.readFileSync(widgetRoot+'/hq-weather.js','utf8'),state={calls:0,failed:false,shown:true,afterRead:()=>{},available:true};
 const context={document:{hidden:false},card:{dataset:{},getClientRects:()=>state.shown?[{}]:[]},status:{dataset:{}},time:{},text:()=>{},AbortSignal,Date,
  fetch:async()=>{state.calls++;if(state.failed)throw Error('unavailable');return {ok:true,json:async()=>{state.afterRead();return {available:state.available,values:{temperature:20,relativeHumidity:40,barometricPressure:1000},age_seconds:0,observed_at:'2026-01-01T00:00:00Z',stale:false};}}}};
 evaluate(source,' async function update(){',' update();RFRefresh.every(',context);return {context,state};
}
function lcd(){
 const source=fs.readFileSync(widgetRoot+'/lcd-control.js','utf8'),state={calls:0,renders:0,failed:false,shown:true,afterRead:()=>{}};
 const context={document:{hidden:false},box:{getClientRects:()=>state.shown?[{}]:[]},status:{dataset:{}},note:{},sleep:{},wake:{},
  requestState:async()=>{state.calls++;if(state.failed)throw Error('unavailable');state.afterRead();return {state:'awake'};},render:()=>state.renders++};
 evaluate(source,'  async function refresh() {','  async function act(action)',context,'let busy=false;');return {context,state};
}
(async()=>{
 {
  const {context:c,state:s}=overview();s.failed=true;assert.equal((await c.loadBriefing(true)).ok,false);assert.match(c.stamp.textContent,/unavailable/);assert.equal(s.calls,1);
  s.failed=false;assert.equal(await c.loadBriefing(true),true);assert.equal(await c.loadBriefing(),false,'fresh briefing cache is a skipped refresh');assert.equal(s.calls,2);
  c.overview.hidden=true;assert.equal(await c.loadBriefing(true),false);assert.equal(s.calls,2);
 }
 {
  const {context:c,state:s}=overview();s.ready=()=>{s.hours=48;c.overview.hidden=true;};assert.equal(await c.loadBriefing(true),false,'obsolete briefing window is not a successful update');assert.equal(s.calls,1);
  vm.runInContext('busy=true',c);c.overview.hidden=false;assert.equal(await c.loadBriefing(true),false,'busy briefing is skipped');
 }
 for(const [failInsights,failCoverage] of [[true,false],[false,true],[true,true]]){
  const {context:c,state:s}=insights();s.failInsights=failInsights;s.failCoverage=failCoverage;assert.equal((await c.load()).ok,false,'partial Insights failures must reach shared refresh controls');assert.match(c.status.textContent,/Some sections unavailable/);assert.equal(s.calls,2);
 }
 {
  const {context:c,state:s}=insights();assert.equal((await c.load()).ok,true);s.ready=()=>{throw Error('render preparation failed')};assert.equal((await c.load()).ok,false,'Insights catch path must report failure');
  c.panel.hidden=true;assert.equal(await c.load(),false);assert.equal(s.calls,4);
 }
 {
  const {context:c,state:s}=insights();s.ready=()=>{s.hours=48;c.panel.hidden=true;};assert.equal(await c.load(),false,'obsolete Insights window is skipped');assert.equal(s.calls,2);
  vm.runInContext('busy=true',c);c.panel.hidden=false;assert.equal(await c.load(),false,'busy Insights is skipped');
 }
 {
  const {context:c,state:s,note}=hourly();s.failed=true;assert.equal((await c.load()).ok,false);assert.match(note.textContent,/stale/);s.failed=false;assert.equal(await c.load(),true);assert.equal(s.renders,1);
  s.shown=false;assert.equal(await c.load(),false);assert.equal(s.calls,2);s.shown=true;c.document.hidden=true;assert.equal(await c.load(),false);
 }
 {
  const {context:c,state:s}=hourly();s.ready=()=>s.hours=48;assert.equal(await c.load(),false,'obsolete hourly evidence window is skipped');assert.equal(s.renders,0);
  vm.runInContext('loading=true',c);assert.equal(await c.load(),false,'busy hourly evidence is skipped');
 }
 {
  const {context:c,state:s}=overview();s.ready=()=>{c.overview.hidden=true;};assert.equal(await c.loadBriefing(true),false,'hidden briefing must not paint even when the time window is unchanged');assert.equal(c.metrics[0].value.textContent,'\u2014');
 }
 {
  const {context:c,state:s}=insights();s.ready=()=>{c.panel.hidden=true;};assert.equal(await c.load(),false,'hidden Insights response does not render or claim freshness');
 }
 {
  const {context:c,state:s}=weather();assert.equal(await c.update(),true);s.failed=true;assert.equal((await c.update()).ok,false);assert.equal(c.status.dataset.level,'red');
  s.failed=false;s.available=false;assert.equal(await c.update(),true,'a successful empty weather status is distinct from a failed request');assert.match(c.status.textContent,/first station/);
  s.shown=false;const calls=s.calls;assert.equal(await c.update(),false);assert.equal(s.calls,calls,'hidden weather does not fetch');
  s.shown=true;s.available=true;s.afterRead=()=>{s.shown=false;};assert.equal(await c.update(),false,'weather hidden during a read does not repaint');
 }
 {
  const {context:c,state:s}=lcd();assert.equal(await c.refresh(),true);assert.equal(s.renders,1);s.failed=true;assert.equal((await c.refresh()).ok,false);assert.equal(c.sleep.disabled,true);assert.equal(c.wake.disabled,true);
  s.failed=false;s.shown=false;const calls=s.calls;assert.equal(await c.refresh(),false);assert.equal(s.calls,calls,'hidden LCD status does not fetch');
  s.shown=true;vm.runInContext('busy=true',c);assert.equal(await c.refresh(),false);assert.equal(s.calls,calls,'an LCD action blocks passive status reads');
  vm.runInContext('busy=false',c);s.afterRead=()=>{s.shown=false;};assert.equal(await c.refresh(),false);assert.equal(s.renders,1,'hidden LCD reply does not repaint');
 }
 {
  const {context:c}=overview();let release,calls=0;
  const data={current:{packets:10,nodes:2,direct:4,unknown_hops:1,observed_pct:100},previous:{packets:2,observed_pct:100}};
  c.DashboardReads.json=()=>{calls++;return calls===1?new Promise(resolve=>release=resolve):Promise.resolve(data);};
  const first=c.loadBriefing(true);assert.equal(await c.loadBriefing(true),false);assert.equal(await c.loadBriefing(true),false);assert.equal(calls,1,'forced refreshes while busy do not overlap');
  release(data);await first;await new Promise(resolve=>setImmediate(resolve));assert.equal(calls,2,'forced busy refresh retains one follow-up for the same time window');
 }
 {
  const {context:c,state:s}=overview(),modes=[];
  s.ready=options=>modes.push(options.immediate());
  assert.equal(await c.loadBriefing(true),true);assert.deepEqual(modes,[false],'automatic briefing paint keeps the interaction quiet period');
  assert.equal(await c.loadBriefing(true,true),true);assert.deepEqual(modes,[false,true],'explicit time-window refresh paints promptly');
  assert.equal(await c.loadBriefing(true),true);assert.deepEqual(modes,[false,true,false],'explicit immediacy does not leak into later automatic refreshes');
 }
 {
  const {context:c,state:s}=overview();let release,calls=0;const modes=[];
  s.ready=options=>modes.push(options.immediate());
  const data={current:{packets:10,nodes:2,direct:4,unknown_hops:1,observed_pct:100},previous:{packets:2,observed_pct:100}};
  c.DashboardReads.json=()=>{calls++;return calls===1?new Promise(resolve=>release=resolve):Promise.resolve(data);};
  const first=c.loadBriefing(true);await c.loadBriefing(true,true);release(data);await first;await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls,2);assert.deepEqual(modes,[true,true],'explicit briefing request promotes an active paint and its one queued follow-up');
 }
 {
  const {context:c,state:s}=insights(),modes=[];
  s.ready=options=>modes.push(options.immediate());
  assert.equal((await c.load()).ok,true);assert.equal((await c.load(true)).ok,true);assert.equal((await c.load()).ok,true);
  assert.deepEqual(modes,[false,true,false],'Insights separates explicit opening/refresh from background painting');
 }
 {
  const {context:c,state:s}=insights();let release,calls=0;const modes=[],paths=[];
  s.ready=options=>modes.push(options.immediate());
  c.get=path=>{paths.push(path);calls++;return calls===1?new Promise(resolve=>release=resolve):Promise.resolve({});};
  const first=c.load();s.hours=48;await c.load(true);await c.load(true);assert.equal(calls,2,'window changes while busy do not overlap Insights reads');
  release({});assert.equal(await first,false,'old selected window does not paint');await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls,4,'latest selected window has exactly one follow-up');assert.deepEqual(paths,['/api/insights?hours=24','/api/coverage','/api/insights?hours=48','/api/coverage']);
  assert.deepEqual(modes,[true,true],'busy explicit window change retains immediate paint for the current selection');
 }
 console.log('PASS: page and widget refresh outcomes, hidden/stale response suppression, partial failures, protected LCD actions and one queued force refresh.');
})().catch(error=>{console.error(error);process.exitCode=1});
