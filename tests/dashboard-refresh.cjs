const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('source/dashboard/templates/index.html','utf8');
const script=html.slice(html.indexOf('const dashboardRefreshes = new Map();'),html.indexOf("document.addEventListener('DOMContentLoaded',()=>requestAnimationFrame(()=>{",html.indexOf('const dashboardRefreshes = new Map();')));
(async()=>{
 for(const [visible,expected] of [['overview',['summary','noc']],['nodes',['summary']],['map',['map','coverage']],['system',['events']],['survey',['survey']],['filter',[]],['utilities',[]]]){
  const calls=[],notice={};const ctx={hours:24,document:{hidden:false,getElementById:()=>notice},dashboardPanelVisible:id=>id===visible,queueMicrotask,Promise};
  for(const [name,label] of [['loadSummary','summary'],['loadNoc','noc'],['loadMap','map'],['loadCoverage','coverage'],['loadEvents','events'],['loadSurvey','survey']])ctx[name]=async()=>calls.push(label);
  vm.createContext(ctx);vm.runInContext(script,ctx);await ctx.refreshDashboard();assert.deepEqual(calls,expected,visible);
 }
 console.log('PASS: visible panels request only their own data; map, events and survey refreshes remain enabled.');
 const notice={},ctx={hours:24,document:{hidden:false,getElementById:()=>notice},dashboardPanelVisible:id=>id==='overview',queueMicrotask,Promise,loadSummary:async()=>({ok:false}),loadNoc:async()=>true};
 vm.createContext(ctx);vm.runInContext(script,ctx);
 assert.equal((await ctx.refreshDashboard()).ok,false,'partial page failure must reach scheduler');
 assert.equal(notice.hidden,false);
 ctx.loadSummary=async()=>{throw new Error('Read failed')};
 assert.equal((await ctx.refreshDashboard()).ok,false,'rejected page read must reach scheduler');
 let release,count=0;ctx.loadSummary=async()=>{count++;await new Promise(resolve=>release=resolve);};
 const first=ctx.refreshDashboard();assert.equal(ctx.refreshDashboard(),first);release();await first;await new Promise(resolve=>setImmediate(resolve));assert.equal(count,1,'duplicate same-page opens must not queue another read');
 console.log('PASS: central failures propagate and duplicate page refreshes coalesce.');
})();
