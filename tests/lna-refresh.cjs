const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

class Events {
  constructor(){this.listeners=new Map();}
  addEventListener(name,fn){const list=this.listeners.get(name)||[];list.push(fn);this.listeners.set(name,list);}
  dispatchEvent(event){for(const fn of this.listeners.get(event.type)||[])fn(event);return true;}
}
const settle=async()=>{for(let i=0;i<5;i++)await new Promise(resolve=>setImmediate(resolve));};
function setup(file,{hidden=true}={}){
  const panel={hidden};const elements=[];
  class Element extends Events {
    constructor(tag){super();this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.textContent='';this.style={};elements.push(this);}
    append(...nodes){this.children.push(...nodes);}
    replaceChildren(...nodes){this.children=[...nodes];}
    setAttribute(name,value){this[name]=value;}
    getClientRects(){return panel.hidden?[]:[{}];}
    after(){} before(){} prepend(...nodes){this.children.unshift(...nodes);}
    querySelector(selector){const all=this.children.flatMap(child=>child instanceof Element?[child,...child.descendants()]:[]);return selector==='[data-history]'?all.find(child=>'history' in child.dataset):null;}
    descendants(){return this.children.flatMap(child=>child instanceof Element?[child,...child.descendants()]:[]);}
  }
  const heading=new Element('h2');heading.textContent='LNA Enabled / Disabled Test';
  const nav=new Element('nav'),main=new Element('main');
  const document={hidden:false,documentElement:{dataset:{}},head:new Element('head'),createElement:tag=>new Element(tag),createTextNode:text=>({textContent:text}),querySelectorAll:selector=>selector==='h2'?[heading]:[],querySelector:selector=>selector==='main'?main:null,getElementById:id=>id==='dashboard-panel-filter'?panel:id==='dashboardTabs'?nav:elements.find(element=>element.id===id)};
  const window=new Events();window.getDashboardHours=()=>window.hours||24;window.LnaSwitches={update(){window.annotations=(window.annotations||0)+1;}};
  const jobs=[],requests=[],responses=new Map(),events=[];
  const experiment={transitions:[{time_utc:'2024-01-15T16:00:00Z',state:'ON'}],unlocked:false};
  const analysis={paired_hours:0,nodes:[],method:'test',limitations:'test'};
  const noise={points:[],latest:null,matched:{paired_hours:0},median_interval_seconds:null};
  const checks=Object.fromEntries(['collector_service','dashboard_service','gateway_service','database_live','receiver_socket','recent_rf'].map(key=>[key,{ok:true,last_packet:'2024-01-17T12:00:00Z'}]));
  const fetch=async url=>{requests.push(url);const response=responses.get(url);if(response)return typeof response==='function'?response():response;return {ok:true,json:async()=>url==='/api/lna-experiment'?experiment:url==='/api/self-test'?{checks}:url.startsWith('/api/lna-analysis')?analysis:noise};};
  const RFRefresh={ready:async()=>{},every:(scope,fn)=>jobs.push({scope,fn})};
  window.addEventListener('rf:lna-analysis',event=>events.push(event));window.addEventListener('rf:lna-noise',event=>events.push(event));
  const context={window,document,fetch,RFRefresh,AbortSignal,CustomEvent:class{constructor(type,options){this.type=type;Object.assign(this,options);}},requestAnimationFrame:fn=>queueMicrotask(fn),setTimeout:fn=>queueMicrotask(fn),Chart:class{constructor(_canvas,config){Object.assign(this,config);}update(){}},console,Date};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../source/dashboard/static',file),'utf8'),context);
  window.dispatchEvent({type:'load'});
  return {window,document,nav,panel,elements,jobs,requests,responses,events};
}
async function run(){
  const controls=setup('lna-controls.js');await settle();
  assert(controls.requests.includes('/api/lna-experiment'),'hidden LNA page still refreshes lightweight switch annotations');
  assert(!controls.requests.some(url=>url.startsWith('/api/lna-analysis')),'hidden page must not start analysis');
  assert.equal(controls.window.annotations,1);
  controls.window.dispatchEvent({type:'dashboard:time-window'});await settle();
  assert(!controls.requests.some(url=>url.startsWith('/api/lna-analysis')),'other-page time changes must not load analysis');
  controls.panel.hidden=false;controls.nav.dispatchEvent({type:'click'});await settle();
  assert.equal(controls.requests.filter(url=>url.startsWith('/api/lna-analysis')).length,1,'entering LNA starts analysis without waiting for poll interval');
  const analysisJob=controls.jobs.find(job=>job.scope==='filter');
  controls.responses.set('/api/lna-analysis?hours=24',{ok:false,json:async()=>({error:'timeout'})});
  assert.equal((await analysisJob.fn()).ok,false,'analysis failure must reach refresh status');
  assert(controls.elements.some(element=>element.textContent.includes('Previously displayed comparisons may be stale')));
  controls.responses.delete('/api/lna-analysis?hours=24');
  assert.equal(await analysisJob.fn(),true);
  assert(!controls.elements.some(element=>element.textContent.includes('Previously displayed comparisons may be stale')),'successful recovery clears stale read error');
  controls.panel.hidden=true;const before=controls.requests.length;
  assert.equal(await analysisJob.fn(),false);assert.equal(controls.requests.length,before+1,'hidden refresh only reads state');
  controls.panel.hidden=false;controls.nav.dispatchEvent({type:'keydown',key:'ArrowRight'});await settle();
  assert.equal(controls.events.length,3,'keyboard navigation also loads visible LNA');

  const leaving=setup('lna-controls.js');await settle();let release;
  leaving.responses.set('/api/lna-experiment',()=>new Promise(resolve=>release=()=>resolve({ok:true,json:async()=>({transitions:[{time_utc:'2024-01-15T16:00:00Z',state:'ON'}],unlocked:false})})));
  leaving.panel.hidden=false;const job=leaving.jobs.find(item=>item.scope==='filter');const pending=job.fn();await settle();leaving.panel.hidden=true;release();
  assert.equal(await pending,false);assert(!leaving.requests.some(url=>url.startsWith('/api/lna-analysis')),'leaving during state read must suppress subsequent analysis');

  const noise=setup('lna-noise.js');await settle();assert.equal(noise.requests.length,0,'hidden noise page makes no request');
  noise.panel.hidden=false;noise.nav.dispatchEvent({type:'click'});await settle();assert.equal(noise.events.length,1,'opening page starts noise read');
  const noiseJob=noise.jobs.find(item=>item.scope==='filter');
  noise.responses.set('/api/lna-noise?hours=24',{ok:false,json:async()=>({})});
  assert.equal((await noiseJob.fn()).ok,false,'noise failure must reach refresh status');
  assert(noise.elements.some(element=>element.textContent.includes('displayed readings may be stale')));
  noise.responses.delete('/api/lna-noise?hours=24');assert.equal(await noiseJob.fn(),true);
  assert(!noise.elements.some(element=>element.textContent.includes('displayed readings may be stale')),'noise recovery clears stale read error');
  noise.panel.hidden=true;const count=noise.requests.length;assert.equal(await noiseJob.fn(),false);assert.equal(noise.requests.length,count);
  console.log('PASS: hidden-page suppression, preserved annotations, click and keyboard entry loads, leave-during-request guard, truthful failures and recovery');
}
run().catch(error=>{console.error(error);process.exitCode=1;});
