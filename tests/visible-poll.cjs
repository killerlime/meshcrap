const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(require('node:path').join(__dirname,'../source/dashboard/static/visible-poll.js'),'utf8');
const settle=()=>new Promise(r=>setImmediate(r));
function harness(){
 const listeners={},windowListeners={},timers=[];let observe;
 const state={shown:false,frameShown:true,now:10000};
 const document={hidden:false,readyState:'complete',body:{},getElementById:()=>({getClientRects:()=>state.shown?[1]:[]}),addEventListener:(n,f)=>listeners[n]=f};
 const context={window:{addEventListener:(n,f)=>windowListeners[n]=f},document,navigator:{onLine:true},Date:class extends Date{static now(){return state.now}},console,setInterval:f=>{timers.push(f);return timers.length},MutationObserver:class{constructor(f){observe=f}observe(){}}};
 vm.runInNewContext(source,context);
 return {context,state,listeners,windowListeners,timers,observe:()=>observe(),tick:()=>timers.forEach(fn=>fn())};
}
(async()=>{
 {
 const h=harness(),{context:c,state:s}=h;let calls=0,release;
 const load=async()=>{calls++;await new Promise(r=>release=r)};
 c.window.MeshcrapPoll.watch('test',load,3000);c.window.MeshcrapPoll.watch('test',load,3000);
 assert.equal(h.timers.length,1,'one scheduler for duplicate registration');h.tick();assert.equal(calls,0);
 s.shown=true;h.observe();assert.equal(calls,1);h.tick();assert.equal(calls,1);
 s.now+=10000;release();await settle();h.tick();assert.equal(calls,1,'interval starts after completion');
 s.now+=3001;h.tick();assert.equal(calls,2);release();await settle();
 c.document.hidden=true;h.listeners.visibilitychange();s.now+=10000;h.tick();assert.equal(calls,2);
 c.document.hidden=false;h.listeners.visibilitychange();assert.equal(calls,3);release();await settle();
 c.navigator.onLine=false;h.windowListeners.offline();s.now+=10000;h.tick();assert.equal(calls,3);
 c.navigator.onLine=true;h.windowListeners.online();assert.equal(calls,4);release();await settle();
 s.shown=false;h.observe();s.now+=10000;h.tick();assert.equal(calls,4);
 }
 {
 const h=harness(),{context:c,state:s}=h;let calls=0,release;s.shown=true;
 c.window.MeshcrapPoll.watch('test',()=>{calls++;return calls===1?new Promise(r=>release=r):undefined},30000);
 assert.equal(calls,1);s.shown=false;h.observe();s.shown=true;h.observe();assert.equal(calls,1,'busy reopen never overlaps');
 release();await settle();h.tick();await settle();assert.equal(calls,2,'reopen during a pending request is retained instead of waiting thirty seconds');h.tick();assert.equal(calls,2);
 }
 {
 const h=harness(),{context:c,state:s}=h;let calls=0;s.shown=true;s.frameShown=false;
 c.window.frameElement={getClientRects:()=>s.frameShown?[1]:[]};
 c.window.MeshcrapPoll.watch('embedded',()=>calls++,30000);h.tick();assert.equal(calls,0,'hidden parent iframe suppresses requests');
 s.frameShown=true;h.tick();await settle();assert.equal(calls,1,'parent reveal is detected even without a child-document mutation');
 s.frameShown=false;h.tick();s.frameShown=true;h.tick();await settle();assert.equal(calls,2,'reopened iframe refreshes before interval expiry');
 }
 console.log('PASS: bounded shared polling, hidden/offline/iframe suppression, immediate reopen/reconnect, retained busy reopens, completion-based intervals and no overlapping requests');
})().catch(error=>{console.error(error);process.exitCode=1});
