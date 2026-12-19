const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const path = require('node:path');
const base = path.resolve(__dirname, '../source/dashboard');
const source = fs.readFileSync(path.join(base, 'static/solar-control.js'), 'utf8');
const helpers = require(path.join(base, 'static/solar-control.js'));
const settle = async () => {for (let i=0;i<5;i++) await new Promise(resolve => setImmediate(resolve));};
const deferred = () => {let resolve; const promise = new Promise(yes => resolve = yes); return {promise, resolve};};
const clone = value => JSON.parse(JSON.stringify(value));
function harness(admin = true) {
  const ids = new Map(), requests = [], intervals = [], listeners = {};
  const clock = {now:2000000000000};
  class Element {
    constructor(tag='div') {this.tagName=tag;this.children=[];this.listeners={};this.dataset={};this.hidden=false;this.disabled=false;this.value='';this.checked=false;this.open=false;this._text='';}
    set id(id){this._id=id;ids.set(id,this)} get id(){return this._id}
    set textContent(value){this._text=String(value);this.children=[]} get textContent(){return this._text+this.children.map(c=>c.textContent).join('')}
    append(...children){for(const item of children){item.parentElement=this;this.children.push(item);if(this.tagName==='select'&&!this.value)this.value=item.value}}
    replaceChildren(...children){this.children=[];if(this.tagName==='select')this.value='';this.append(...children)}
    querySelectorAll(selector){const all=this.children.flatMap(item=>[item,...item.querySelectorAll(selector)]);return all.filter(item=>selector==='details[open]'?item.tagName==='details'&&item.open:selector==='button'?item.tagName==='button':false)}
    querySelector(selector){return this.querySelectorAll(selector)[0]||null}
    addEventListener(type,callback){this.listeners[type]=callback} setCustomValidity(value){this.validation=value} reportValidity(){return !this.validation}
    showModal(){this.open=true} close(){this.open=false} focus(){this.focused=true} remove(){this.removed=true} click(){return this.onclick?.()}
    get selectedOptions(){return this.children.filter(child=>child.value===this.value)}
  }
  const html=fs.readFileSync(path.join(base,'templates/solar-control.html'),'utf8');
  for(const match of html.matchAll(/<(\w+)\b[^>]*\bid="([^"]+)"/g)){const item=new Element(match[1]);item.id=match[2];}
  const get=id=>ids.get(id);
  get('unlock').append(new Element('button'));
  for(const op of ['favorite','unfavorite','ignore','unignore','remove_node','reboot']){const item=new Element('option');item.value=op;item.textContent=op;get('operation').append(item)}
  const document={hidden:false,body:new Element('body'),getElementById:get,createElement:tag=>new Element(tag),addEventListener:(type,callback)=>listeners[type]=callback};
  const saved={configured:true,selected:true,controls_enabled:true,connected:true,metadata_ready:true,session_ready:true,pending:false,retry_after:0,target_label:'Test remote',target_id:'!01234567',receiver_label:'Test collector',receiver_id:'!89abcdef',catalog:[{id:'metadata',label:'Metadata',readable:true,editable:false},{id:'config.device',label:'Device',readable:true,editable:true},{id:'config.lora',label:'LoRa',readable:true,editable:true}],reports:{'config.device':{revision:'a'.repeat(64),observed_at:clock.now/1000,can_edit:true,stale:false,fields:[{name:'role',label:'Role',type:'enum',options:['CLIENT','CLIENT_MUTE'],value:'CLIENT',editable:true},{name:'admin_key',label:'Admin key',type:'bytes',value:'SECRET',secret:true,editable:false}]}},jobs:[]};
  const other=clone(saved);other.target_id='!11223344';other.target_label='Test second remote';other.jobs=[{request_id:'other-job',action:'solar_read',section:'metadata',status:'response',requested_at:clock.now/1000}];
  const targets=[{target_id:saved.target_id,label:saved.target_label,key_status:'pinned',key_fingerprint:'a'.repeat(64),eligible:true,admin_access:'undetermined'},{target_id:other.target_id,label:other.target_label,key_status:'unregistered',key_fingerprint:'b'.repeat(64),eligible:true,admin_access:'undetermined'}];
  const state={saved,other,targets,byTarget:{[saved.target_id]:saved,[other.target_id]:other},admin,reply:null,fail:null,confirm:true,clock,requests,intervals,document,get};
  const fetch=async(url,options={})=>{
    const body=options.body?JSON.parse(options.body):null;requests.push({url,body});
    if(url.endsWith('/session'))return {ok:true,status:200,json:async()=>({admin:state.admin})};
    if(url.endsWith('/unlock'))return {ok:true,status:200,json:async()=>({ok:true})};
    if(state.fail)return {ok:false,status:state.fail,json:async()=>({error:'Test access denied'})};
    if(state.reply){const result=await state.reply(url,body);if(result!==undefined)return {ok:true,status:200,json:async()=>({ok:true,data:result})};}
    const target=body?.target_id || new URL(url,'http://example.test').searchParams.get('target_id');
    const data=body?.action==='solar_targets'?{targets:clone(state.targets),default_target_id:saved.target_id}:body?.action==='solar_state'||body?.action==='solar_select'||url.includes('/report?')?clone(state.byTarget[target]):body?.action==='solar_preview'?{target_id:target,...{preview_id:'c'.repeat(32),expires_at:clock.now/1000+240,changes:[{field:'role',before:'CLIENT',after:'CLIENT_MUTE'}],warning:'Test warning'}}:{target_id:target,status:'submitted',message:'Recorded once'};
    return {ok:true,status:200,json:async()=>({ok:true,data})};
  };
  const context={document,console,crypto:crypto.webcrypto,AbortSignal,URL,Blob,fetch,Date:class extends Date{static now(){return clock.now}},setInterval:fn=>intervals.push(fn),setTimeout:()=>0,confirm:()=>state.confirm};
  vm.runInNewContext(source,context,{filename:'solar-control.js'});
  return state;
}
(async()=>{
  assert.equal(helpers.nodeId('!ABCDEF01'),'!abcdef01');
  for(const input of ['!00000000','!ffffffff','abcdef01','!123'])assert.throws(()=>helpers.nodeId(input));
  const block={name:'ignore_incoming',label:'Blocklist',type:'number',repeated:true};
  assert.deepEqual(helpers.readValue(block,{value:'!01234567\n2309737967'}),[0x01234567,0x89abcdef]);
  for(const value of ['-1','4294967295','0','12.5','NaN','Infinity'])assert.throws(()=>helpers.readValue(block,{value}));
  assert.throws(()=>helpers.collectChanges([{field:{type:'string'},input:{value:'bad'},path:['__proto__','polluted'],initial:'"old"'}]));
  assert.equal({}.polluted,undefined);
  assert.throws(()=>helpers.readValue({type:'number',name:'wide',label:'Wide'}, {value:'9007199254740993'}));
  assert.match(helpers.statusNames.acknowledged,/not verified/);assert.match(helpers.statusNames.verified,/readback/);
  assert.match(helpers.sendBlock({configured:true,controls_enabled:true,connected:true,pending:true},0),/Waiting/);
  {
    const h=harness(false);await settle();
    assert.deepEqual(h.requests.map(x=>x.url),['/api/node-control/session']);
    assert.equal(h.get('unlock').hidden,false);assert.equal(h.get('controls').hidden,true);
  }
  {
    const h=harness();await settle();
    assert.deepEqual(h.requests.map(x=>x.body?.action).filter(Boolean),['solar_targets','solar_state'],'opening lists and reads saved state without pinning or RF');
    assert.equal(h.get('section').value,'metadata');
    assert.equal(h.get('receiver').textContent,'Test collector · !89abcdef');
    assert.equal(h.get('read').disabled,false);
    const option=h.get('section').children[0];await h.get('refresh').onclick();assert.equal(h.get('section').children[0],option,'passive refresh preserves unchanged selector DOM');
    h.saved.metadata_ready=false;await h.get('refresh').onclick();h.get('section').value='config.device';h.get('section').onchange();
    assert.equal(h.get('read').disabled,true,'metadata must be read first');
  }
  {
    const h=harness();await settle();h.get('section').value='config.device';h.get('section').onchange();
    const input=h.get('remote-field-1');assert(input);assert.equal(input.value,'CLIENT');
    assert(!h.get('fields').textContent.includes('SECRET'),'secret values never render');
    input.value='CLIENT_MUTE';h.get('settings').listeners.input();
    h.saved.reports['config.device'].revision='b'.repeat(64);h.saved.reports['config.device'].fields[0].value='CLIENT';
    await h.get('refresh').onclick();assert.equal(input.value,'CLIENT_MUTE','saved refresh preserves edits');
    assert.equal(h.get('newer').hidden,false);assert.equal(h.get('preview').disabled,true,'stale edit revision cannot be reviewed');
    h.get('useLatest').onclick();assert.equal(h.get('newer').hidden,true);
  }
  {
    const h=harness();h.saved.reports['config.device'].can_edit=false;h.saved.reports['config.device'].stale=true;await settle();h.get('section').value='config.device';h.get('section').onchange();
    assert.equal(h.get('preview').disabled,true);
    h.saved.reports['config.device'].can_edit=true;h.saved.reports['config.device'].stale=false;await h.get('refresh').onclick();
    assert.equal(h.get('preview').disabled,false,'fresh reply with unchanged revision enables the editor');
  }
  {
    const h=harness();await settle();h.get('section').value='config.device';h.get('section').onchange();h.get('remote-field-1').value='CLIENT_MUTE';h.get('settings').listeners.input();
    await h.get('settings').onsubmit({preventDefault(){}});
    assert(h.get('confirm').open);assert.equal(h.requests.filter(x=>x.body?.action==='solar_apply').length,0,'preview never applies');
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_preview').length,1);
    await h.get('apply').onclick();await h.get('apply').onclick();
    const sent=h.requests.filter(x=>x.body?.action==='solar_apply');assert.equal(sent.length,1,'double click cannot apply twice');
    assert.deepEqual(Object.keys(sent[0].body).sort(),['action','preview_id','request_id','target_id']);
    assert.equal(sent[0].body.target_id,'!01234567');
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_read').length,0,'write never auto-reads RF');
  }
  {
    const h=harness();await settle();h.get('section').value='config.device';h.get('section').onchange();h.get('remote-field-1').value='CLIENT_MUTE';
    await h.get('settings').onsubmit({preventDefault(){}});h.clock.now+=241000;h.intervals[0]();
    assert.equal(h.get('apply').disabled,true,'expired preview is not sent');await h.get('apply').onclick();
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_apply').length,0);
  }
  {
    const h=harness();await settle();h.get('operation').value='reboot';h.get('operation').onchange();
    assert.equal(h.get('nodeLabel').hidden,true);
    h.get('operationForm').onsubmit({preventDefault(){}});await h.get('apply').onclick();
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_operation').length,0,'reboot requires target confirmation');
    h.get('confirmNode').value='!01234567';await h.get('apply').onclick();
    const body=h.requests.find(x=>x.body?.action==='solar_operation').body;
    assert.equal(body.operation,'reboot');assert(!('node_id' in body),'reboot always targets configured remote');
  }
  {
    const h=harness();await settle();h.saved.pending=true;await h.get('refresh').onclick();let count=h.requests.length;
    h.document.hidden=true;h.clock.now+=6000;h.intervals[0]();await settle();assert.equal(h.requests.length,count,'hidden page does not poll');
    h.document.hidden=false;h.intervals[0]();await settle();assert.equal(h.requests.length,count+1);assert.equal(h.requests.at(-1).body.action,'solar_state','polling only reads saved state');
    h.saved.pending=false;await h.get('refresh').onclick();count=h.requests.length;h.clock.now+=6000;h.intervals[0]();await settle();assert.equal(h.requests.length,count,'idle page does not poll');
  }
  {
    const h=harness();await settle();const wait=deferred();let old=true;
    h.reply=async(_url,body)=>body.action==='solar_state'&&old?(old=false,await wait.promise):undefined;
    const refresh=h.get('refresh').onclick();const sent=h.get('read').onclick();await settle();
    wait.resolve(clone(h.saved));await Promise.all([refresh,sent]);
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_read').length,1);
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_state').length,3,'submission refreshes after any older saved read');
  }
  {
    const h=harness();await settle();h.get('section').value='config.device';h.get('section').onchange();
    h.fail=401;await h.get('refresh').onclick();assert.equal(h.get('controls').hidden,true);assert.equal(h.get('fields').children.length,0);assert.equal(h.get('jobs').children.length,0);
  }
  {
    const h=harness(false);await settle();h.get('key').value='example';await h.get('unlock').onsubmit({preventDefault(){}});
    assert.equal(h.get('targetPicker').value,'!01234567','unlock loads the default saved target');
    assert.deepEqual(h.requests.filter(x=>x.body?.action).map(x=>x.body.action),['solar_targets','solar_state'],'unlock does not pin or send RF');
  }
  {
    const h=harness();await settle();const wait=deferred();let hold=true;
    h.reply=async(_url,body)=>body?.action==='solar_state'&&body.target_id==='!01234567'&&hold?(hold=false,await wait.promise):undefined;
    const old=h.get('refresh').onclick();h.get('targetPicker').value='!11223344';await h.get('targetPicker').onchange();
    assert.match(h.get('target').textContent,/second remote/,'second target renders without waiting for old read');
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_select').length,1);
    wait.resolve(clone(h.saved));await old;
    assert.match(h.get('target').textContent,/second remote/,'late first-target response cannot replace identity');
    assert(h.get('jobs').textContent.includes('other-job'),'per-target saved jobs stay separate');
    assert.equal(h.requests.filter(x=>['solar_read','solar_apply','solar_operation'].includes(x.body?.action)).length,0,'switching does not send RF');
    await h.get('download').onclick();assert.equal(h.requests.at(-1).url,'/api/solar-control/report?target_id=!11223344');
    const link=h.document.body.children.at(-1);assert.equal(link.download,'remote-admin-report-11223344.json');
  }
  {
    const h=harness();await settle();h.get('section').value='config.device';h.get('section').onchange();h.get('remote-field-1').value='CLIENT_MUTE';h.get('settings').listeners.input();
    h.confirm=false;h.get('targetPicker').value='!11223344';await h.get('targetPicker').onchange();assert.equal(h.get('targetPicker').value,'!01234567');assert.equal(h.get('remote-field-1').value,'CLIENT_MUTE');
    h.confirm=true;await h.get('settings').onsubmit({preventDefault(){}});assert(h.get('confirm').open);
    h.get('targetPicker').value='!11223344';await h.get('targetPicker').onchange();assert.equal(h.get('confirm').open,false,'target switch closes old preview');
    await h.get('apply').onclick();assert.equal(h.requests.filter(x=>x.body?.action==='solar_apply').length,0,'old-target preview cannot be sent');
  }
  {
    const h=harness();h.saved.selected=false;h.targets[0].key_status='unregistered';await settle();
    assert.equal(h.get('read').disabled,true);assert.equal(h.get('activateTarget').disabled,false);
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_select').length,0,'initial unregistered default is not auto-pinned');
    h.saved.selected=true;await h.get('activateTarget').onclick();
    assert.deepEqual(h.requests.find(x=>x.body?.action==='solar_select').body,{action:'solar_select',target_id:'!01234567',key_fingerprint:'a'.repeat(64)});
  }
  {
    const h=harness();h.targets[1].eligible=false;h.targets[1].key_status='changed';h.targets[1].eligibility_reason='Cached key changed';await settle();
    h.get('targetPicker').value='!11223344';await h.get('targetPicker').onchange();
    assert.equal(h.get('read').disabled,true);assert.equal(h.get('reviewOperation').disabled,true);assert.match(h.get('targetKey').textContent,/Key changed/);
    assert(h.get('jobs').textContent.includes('other-job'),'blocked targets retain saved history');
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_select').length,0,'changed key is never silently re-pinned');
  }
  {
    const h=harness();await settle();h.reply=async(_url,body)=>body?.action==='solar_state'?clone(h.other):undefined;
    await h.get('refresh').onclick();assert.match(h.get('status').textContent,/different radio/);assert.match(h.get('target').textContent,/Test remote/);assert(!h.get('jobs').textContent.includes('other-job'));
  }
  {
    const h=harness();h.fail=503;await settle();assert.equal(h.get('status').textContent,'Test access denied','initial load error is not replaced by a success message');
  }
  {
    const h=harness();h.targets[1].eligible=false;h.targets[1].key_status='unavailable';h.targets[1].eligibility_reason='No current cached key';await settle();
    h.get('targetPicker').value='!11223344';await h.get('targetPicker').onchange();assert.match(h.get('targetKey').textContent,/unavailable/);assert.equal(h.get('read').disabled,true);
  }
  {
    const h=harness();h.other.pending=true;h.other.jobs=[];await settle();h.get('targetPicker').value='!11223344';await h.get('targetPicker').onchange();
    assert.equal(h.get('read').disabled,true);assert.equal(h.get('reviewOperation').disabled,true);assert.match(h.get('cooldown').textContent,/another radio/);assert.equal(h.requests.filter(x=>x.body?.action==='solar_read').length,0);
  }
  {
    const h=harness();await settle();assert.equal(h.get('targetAccess').textContent,'Access not checked');h.saved.reports['config.device'].admin_access_confirmed=true;await h.get('refresh').onclick();assert.match(h.get('targetAccess').textContent,/Admin reply received/);
  }
  {
    const h=harness();
    h.reply=async(_url,body)=>body?.action==='solar_targets'?{targets:clone(h.targets),default_target_id:'!11223344'}:undefined;
    await settle();
    assert.equal(h.get('targetPicker').value,'!01234567','legacy preferred radio does not override ordinary list order');
    assert.equal(h.requests.filter(x=>x.body?.action==='solar_select'||['solar_read','solar_apply','solar_operation'].includes(x.body?.action)).length,0,'opening the page does not pin or contact a radio');
  }
  console.log('Remote-admin UI: 22 browser-flow checks and input/status validation passed.');
})().catch(error=>{console.error(error);process.exitCode=1});
