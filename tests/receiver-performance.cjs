const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element{
 constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.hidden=false;this.value='';this.textContent='';}
 append(...items){this.children.push(...items);if(this.tagName==='select'&&!this.value)this.value=items[0]?.value||'';}
 replaceChildren(...items){this.children=[];this.value='';this.append(...items);}
 setAttribute(k,v){this[k]=v;}removeAttribute(k){delete this[k];}
 addEventListener(k,fn){this.listeners[k]=fn;}click(){this.listeners.click?.({target:this});}
 querySelectorAll(selector){const all=this.children.flatMap(n=>[n,...n.querySelectorAll('*')]);return selector==='*'?all:all.filter(n=>selector==='[role=tab]'?n.role==='tab':n.className?.split(' ').includes(selector.slice(1)));}
}
const settle=async()=>{for(let i=0;i<8;i++)await new Promise(resolve=>setImmediate(resolve));};
const text=n=>[n.textContent,...n.children.map(text)].join(' ');
const at='2026-12-14T12:00:00+00:00';
let runs=[{id:'old-router',label:'Old ROUTER',from_role:'ROUTER_LATE',to_role:'ROUTER',changed_at:at}];
let current='ROUTER',refresh,requests=[];
const nav=new Element('nav'),main=new Element('main'),roots=[nav,main];nav.id='dashboardTabs';
const phase=id=>({id,start:at,end:at,elapsed_hours:1,connected_hours:1,coverage_pct:100,channel:{},air:{},voltage:{},battery:{},snr:{},noise:{},counter_rates:{},counter_hours:{}});
const context={console,Date,URLSearchParams,AbortController,AbortSignal,setTimeout,clearTimeout,queueMicrotask,location:{hash:''},
 document:{readyState:'complete',createElement:tag=>new Element(tag),getElementById:id=>roots.flatMap(n=>[n,...n.querySelectorAll('*')]).find(n=>n.id===id)||null,querySelector:selector=>selector==='main'?main:null},
 RFRefresh:{every(_name,fn){refresh=fn;},ready:async()=>{}},
 fetch:async url=>{requests.push(url);if(url==='/api/receiver-performance/config')return {ok:true,json:async()=>({enabled:true,experiments:runs,windows:[{hours:24,label:'24 hours'}]})};
  const chosen=new URL(url,'http://localhost').searchParams.get('experiment');const trial=chosen==='latest'?runs[0]:runs.find(t=>t.id===chosen);assert(trial);
  return {ok:true,json:async()=>({experiment:trial,receiver:{name:'Test receiver'},phases:[phase('before'),phase('after')],hours:24,generated:at,connected:true,warnings:[],bins:[],assessment:'Measured',role_tracking:{current_role:current,last_confirmed_at:at,periods:[{role:current,start:at,last_confirmed_at:at,end:null}]}})};}};
context.window=context;vm.createContext(context);vm.runInContext(fs.readFileSync('source/dashboard/static/receiver-performance.js','utf8'),context);
(async()=>{
 await settle();const select=context.document.getElementById('performance-experiment');assert.equal(select.value,'latest');
 context.document.getElementById('dashboard-tab-performance').click();await settle();assert(text(main).includes('ROUTER_LATE → ROUTER'));
 runs=[{id:'new-late',label:'New ROUTER_LATE',from_role:'ROUTER',to_role:'ROUTER_LATE',changed_at:at},...runs];current='ROUTER_LATE';
 await refresh();assert.equal(select.value,'latest');assert(select.children.some(n=>n.value==='new-late'));assert(text(main).includes('ROUTER → ROUTER_LATE'));assert(text(main).includes('Latest RF-confirmed role: ROUTER_LATE'));
 select.value='old-router';select.listeners.change();await settle();assert(text(main).includes('ROUTER_LATE → ROUTER'));
 runs=[{id:'third-router',label:'Third ROUTER',from_role:'ROUTER_LATE',to_role:'ROUTER',changed_at:at},...runs];current='ROUTER';
 await refresh();assert.equal(select.value,'old-router');assert(requests.at(-1).includes('experiment=old-router'));assert(select.children.some(n=>n.value==='third-router'));
 assert(requests.every(url=>url.startsWith('/api/receiver-performance')),'Page must use saved performance APIs only');
 console.log('PASS: latest role follows new runs without reload; historical selection remains selected; refreshed role history uses passive APIs only');
})().catch(error=>{console.error(error);process.exitCode=1;});
