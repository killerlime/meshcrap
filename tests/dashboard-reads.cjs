const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('source/dashboard/static/recovery-client.js','utf8');
function setup(fetch){
 const context={window:{fetch},location:new URL('http://localhost/'),URL,Request,AbortController,AbortSignal,structuredClone,Date};
 vm.createContext(context);vm.runInContext(source,context);return context.window;
}
(async()=>{
 let calls=0,release;
 const gate=new Promise(resolve=>release=resolve);
 const app=setup(async()=>{calls++;await gate;return {ok:true,status:200,json:async()=>({rows:[{name:'Example'}]})};});
 const a=app.DashboardReads.json('/api/insights?hours=24'),b=app.DashboardReads.json('/api/insights?hours=24');
 assert.equal(calls,1,'same passive read must share its in-flight request');release();
 const [first,second]=await Promise.all([a,b]);first.rows[0].name='Edited';assert.equal(second.rows[0].name,'Example');
 assert.equal((await app.DashboardReads.json('/api/insights?hours=24')).rows[0].name,'Example');assert.equal(calls,1);
 await app.DashboardReads.json('/api/insights?hours=12');assert.equal(calls,2,'time windows must stay separate');
 for(const path of ['/api/node-control/session','/api/messages','https://elsewhere.example/api/map'])await assert.rejects(app.DashboardReads.json(path),/Unsupported/);
 assert.equal(calls,2,'sensitive or external reads never enter cache');
 let attempts=0;
 const recovery=setup(async()=>{attempts++;return {ok:attempts>1,status:attempts>1?200:503,json:async()=>({ok:true})};});
 await assert.rejects(recovery.DashboardReads.json('/api/map'),/503/);assert.equal(attempts,1,'no automatic retry');
 await recovery.DashboardReads.json('/api/map');assert.equal(attempts,2,'failed entries are evicted');
 let bodySignal;
 const slow=setup(async(_,{signal})=>{bodySignal=signal;return {ok:true,status:200,json:()=>new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(new Error('body aborted')),{once:true}))};});
 const controller=new AbortController(),response=await slow.fetch('/api/map',{signal:controller.signal}),body=response.json();
 controller.abort();await assert.rejects(body,/body aborted/);assert.equal(bodySignal.aborted,true,'caller cancellation survives receipt of headers');
 const releases=[];let started=0;
 const bounded=setup(async()=>{started++;return new Promise(resolve=>releases.push(()=>resolve({ok:true,status:200,json:async()=>({ok:true})})));});
 const pending=Array.from({length:25},(_,i)=>bounded.DashboardReads.json('/api/map?hours='+i));
 assert.equal(started,24,'all-pending cache stays bounded');
 const duplicate=bounded.DashboardReads.json('/api/map?hours=0');assert.equal(started,24,'pending entries must not be evicted');
 releases[0]();await pending[0];await new Promise(resolve=>setImmediate(resolve));assert.equal(started,25);
 releases.slice(1).forEach(resolve=>resolve());await Promise.all([...pending,duplicate]);
 console.log('PASS: shared passive reads, independent callers, separate windows, exclusions, failure recovery, body cancellation and bounded pending requests');
})().catch(error=>{console.error(error);process.exitCode=1;});
