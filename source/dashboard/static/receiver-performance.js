/* Real receiver measurements. No radio sends or configuration writes. */
(() => {
 'use strict';
 const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
 const valid=n=>typeof n==='number'&&Number.isFinite(n);
 const fmt=(n,d=1)=>valid(n)?n.toLocaleString(undefined,{maximumFractionDigits:d}):'Unavailable';
 const date=t=>new Date(t).toLocaleString(undefined,{timeZone:'America/Chicago',month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
 const runLabel=t=>t.automatic?`${t.receiver_name||t.receiver} · ${t.from_role} → ${t.to_role} · ${date(t.changed_at)}`:t.label;
 async function init(){
  const nav=document.getElementById('dashboardTabs'),main=document.querySelector('main');
  if(!nav||!main||document.getElementById('dashboard-tab-performance'))return;
  let setup;try{const r=await fetch('/api/receiver-performance/config',{cache:'no-store',signal:AbortSignal.timeout(8000)});if(!r.ok)return;setup=await r.json();}catch{return;}
  if(!setup.enabled)return;
  const tab=el('button','Receiver performance');tab.id='dashboard-tab-performance';tab.type='button';tab.setAttribute('role','tab');tab.setAttribute('aria-controls','dashboard-panel-performance');tab.setAttribute('aria-selected','false');tab.tabIndex=-1;
  const panel=el('section',null,'dashboard-panel receiver-performance');panel.id='dashboard-panel-performance';panel.hidden=true;panel.tabIndex=0;panel.setAttribute('role','tabpanel');panel.setAttribute('aria-labelledby',tab.id);
  const heading=el('div',null,'console-panel-heading'),subtitle=el('p');heading.append(el('h2','Receiver performance'),subtitle);panel.append(heading);
  const tools=el('div',null,'performance-tools');
  function select(label,items){const wrap=el('label',label),s=el('select');items.forEach(([value,text])=>{const o=el('option',text);o.value=value;s.append(o);});wrap.append(s);tools.append(wrap);return s;}
  const trial=select('Monitoring run',[['latest','Latest observed role change · automatic'],...setup.experiments.map(t=>[t.id,runLabel(t)])]);trial.id='performance-experiment';trial.value='latest';
  const windows=setup.windows||[{hours:6,label:'6 hours'},{hours:24,label:'24 hours'},{hours:72,label:'72 hours'}];
  const windowSelect=select('Time window',windows.map(w=>[w.hours,w.label]));windowSelect.value='24';windowSelect.id='performance-window';
  const csv=el('a','Download CSV','performance-download');tools.append(csv);panel.append(tools);
  const status=el('p','Open this page to read saved measurements.','performance-status');status.setAttribute('role','status');panel.append(status);
  const body=el('div');panel.append(body);nav.append(tab);main.append(panel);
  let data=null,controller=null,busy=false,queued=false,loadedKey=null,charts=[];
  const key=()=>trial.value+':'+windowSelect.value;
  function table(title,heads,rows,parent=body){const wrap=el('div',null,'performance-table'),t=el('table');t.append(el('caption',title));const tr=el('tr');heads.forEach(text=>{const th=el('th',text);th.scope='col';tr.append(th);});const head=el('thead');head.append(tr);t.append(head);const tb=el('tbody');for(const row of rows){const r=el('tr');row.forEach((v,i)=>{const cell=el(i?'td':'th',String(v));if(!i)cell.scope='row';r.append(cell);});tb.append(r);}t.append(tb);wrap.append(t);parent.append(wrap);}
  function render(){
   charts.forEach(c=>c.destroy());charts=[];body.replaceChildren();if(!data)return;
   const [before,after]=data.phases,t=data.experiment,baseline=t.mode==='baseline';
   subtitle.textContent=baseline?(t.ended_at?'Completed baseline before the role changed':'Fresh measurements since the baseline reset'):t.after_ended_at?'Completed comparison · later role changes excluded':'Measured results before and after a role change';
   const banner=el('div',null,'performance-marker');banner.append(el('strong',baseline?`${data.receiver.name}: ${t.to_role} baseline`:`${data.receiver.name}: ${t.from_role} → ${t.to_role}`),el('span',`${baseline?'Reset':'First observed'} ${date(baseline?t.started_at:t.changed_at)} · America/Chicago`),el('small',t.marker_source));body.append(banner);
   const state=el('p',`${data.connected?'Collector connected':'Collector not currently confirmed connected'} · Last saved RF: ${data.latest_rf?date(data.latest_rf):'Unavailable'}`,'muted');body.append(state);
   const tracking=data.role_tracking;
   if(tracking){
    body.append(el('p',`Latest RF-confirmed role: ${tracking.current_role} · confirmed ${date(tracking.last_confirmed_at)}. New role announcements are tracked automatically.`,'performance-assessment'));
    const history=el('details');history.append(el('summary','Observed role history'));body.append(history);
    table('Separate role periods',['Role','First observed / reset','Last confirmed','Period'],tracking.periods.map(p=>[p.role,date(p.start),date(p.last_confirmed_at),p.end?'Completed':'Ongoing']),history);
    history.append(el('p','Intervals between the last old-role announcement and first new-role announcement are unconfirmed and excluded. Repeated visits to the same role remain separate periods.','muted'));
   }
   const span=windows.find(w=>w.hours===data.hours)?.label||`${data.hours} hours`;
   body.append(el('p',`${baseline?'Viewing up to':'Up to'} ${span}${baseline?' of this baseline':' on each side of the role change'} · available measurements only${data.bucket_seconds?' · '+fmt(data.bucket_seconds/3600,1)+'-hour chart intervals':''}. Reset and confirmed role-period boundaries apply.`,'muted'));
   body.append(el('p',data.assessment,'performance-assessment'));
   for(const warning of data.warnings||[])body.append(el('p',warning,'performance-warning'));
   const duration=el('div',null,'performance-windows');for(const [p,label] of (baseline?[[after,t.to_role]]:[[before,t.from_role],[after,t.to_role]])){const box=el('div',null,'card');box.append(el('h3',`${baseline?'Baseline':p.id==='before'?'Before':'After'} · ${label}`),el('p',`${date(p.start)} – ${date(p.end)}`),el('p',`${fmt(p.connected_hours,2)} connected hours · ${fmt(p.coverage_pct)}% collection coverage`));duration.append(box);}body.append(duration);
   const change=(a,b,unit='',digits=1)=>valid(a)&&valid(b)?`${b-a>0?'+':''}${fmt(b-a,digits)}${unit==='%'?' pp':unit}`:'Unavailable';
   const rows=[];
   function metric(label,a,b,unit='',digits=1){rows.push(baseline?[label,valid(b)?fmt(b,digits)+unit:'Unavailable']:[label,valid(a)?fmt(a,digits)+unit:'Unavailable',valid(b)?fmt(b,digits)+unit:'Unavailable',change(a,b,unit,digits)]);}
   metric('Channel busy · median',before.channel.median,after.channel.median,'%');
   metric('Channel busy · 95th percentile',before.channel.p95,after.channel.p95,'%');
   metric('Transmit airtime · median',before.air.median,after.air.median,'%');
   metric('Radio receptions / counter hour',before.counter_rates.rx,after.counter_rates.rx);
   metric('Transmissions / counter hour',before.counter_rates.tx,after.counter_rates.tx);
   metric('Relays / counter hour',before.counter_rates.relays,after.counter_rates.relays);
   metric('Canceled relays / counter hour',before.counter_rates.canceled,after.counter_rates.canceled);
   metric('Duplicate receptions / counter hour',before.counter_rates.duplicates,after.counter_rates.duplicates);
   metric('Bad receptions / all receptions',before.bad_pct,after.bad_pct,'%');
   metric('Unique saved RF packets / connected hour',before.rf_per_hour,after.rf_per_hour);
   metric('Unique senders in window',before.unique_senders,after.unique_senders,'',0);
   metric('Direct senders in window',before.direct_senders,after.direct_senders,'',0);
   metric('Received SNR · median, last hop',before.snr.median,after.snr.median,' dB');
   metric('Noise floor · median',before.noise.median,after.noise.median,' dBm');
   metric('Supply/battery voltage · median',before.voltage.median,after.voltage.median,' V',2);
   metric('Battery reading · latest',before.battery.latest,after.battery.latest,'%');
   table(baseline?'Baseline measurements':'Measured comparison',baseline?['Measurement',t.to_role]:['Measurement',`Before · ${t.from_role}`,`After · ${t.to_role}`,'Difference'],rows);
   const power=p=>p.external_power===true?'external power':p.external_power===false?'battery':'unavailable';
   body.append(el('p',`Power report: ${baseline?power(after):`before ${power(before)}; after ${power(after)}`}. A zero voltage or a 101 battery code is not shown as a battery measurement.`,'muted'));
   if(window.Chart){
    const plots=el('div',null,'performance-plots');body.append(plots);
    function plot(title,series,axis){const box=el('section',null,'card');box.append(el('h3',title));const wrap=el('div',null,'performance-chart'),canvas=el('canvas');canvas.setAttribute('role','img');canvas.setAttribute('aria-label',title+'; exact values in the table below');wrap.append(canvas);box.append(wrap);plots.append(box);
     const marker={id:'roleChange',afterDraw(chart){if(baseline)return;const x=chart.scales.x.getPixelForValue(Date.parse(t.changed_at)),{ctx,chartArea:a}=chart;if(x<a.left||x>a.right)return;ctx.save();ctx.strokeStyle='#d6b570';ctx.setLineDash([5,4]);ctx.beginPath();ctx.moveTo(x,a.top);ctx.lineTo(x,a.bottom);ctx.stroke();ctx.restore();}};
     charts.push(new Chart(canvas,{type:'line',plugins:[marker],data:{datasets:series.map(([label,key,color])=>({label,borderColor:color,backgroundColor:color,data:data.bins.map(b=>({x:Date.parse(b.time),y:b[key]})),spanGaps:false,pointRadius:1,borderWidth:2}))},options:{responsive:true,maintainAspectRatio:false,animation:false,parsing:false,plugins:{legend:{labels:{color:'#d8d4c8'}}},scales:{x:{type:'linear',ticks:{color:'#b9b5aa',maxTicksLimit:5,callback:v=>new Date(v).toLocaleTimeString(undefined,{timeZone:'America/Chicago',hour:'numeric',minute:'2-digit'})},title:{display:true,text:baseline?'America/Chicago':'America/Chicago · dashed line = role change',color:'#b9b5aa'}},y:{beginAtZero:true,ticks:{color:'#b9b5aa'},title:{display:true,text:axis,color:'#b9b5aa'}}}}}));}
    plot('Airtime over time',[['Channel busy · median','channel','#d6b570'],['Transmit airtime · median','air','#86b8aa']],'Percent');
    plot('Saved RF reception rate',[['Unique packets / connected hour','rf_per_hour','#b3b8c0']],'Packets / connected hour');
   }
   const details=el('details');details.append(el('summary','Sample coverage and exact time buckets'));body.append(details);
   table('Counter measurement coverage',baseline?['Counter','Baseline hours']:['Counter','Before hours','After hours'],Object.keys(before.counter_hours).map(k=>baseline?[k,fmt(after.counter_hours[k],2)]:[k,fmt(before.counter_hours[k],2),fmt(after.counter_hours[k],2)]),details);
   table('Time buckets',['Starts · America/Chicago','Role period','Connected hours','Saved RF / hour','Channel median %','TX airtime median %'],data.bins.map(b=>[date(b.time),baseline?'baseline':b.phase,fmt(b.connected_hours,2),fmt(b.rf_per_hour),fmt(b.channel),fmt(b.air)]),details);
   const notes=el('details');notes.append(el('summary',baseline?'About these measurements':'What this comparison can tell us'));
   for(const text of [
    'This is an observation, not a controlled delivery test. More received packets or unique senders does not by itself prove that messages reached their destinations. Changes in mesh activity, weather, propagation and time of day can affect the comparison.',
    baseline?'All measurements and counter pairs start at or after the reset. The selected window ends at the recorded baseline end when present, otherwise now. Older collector history is retained separately and does not enter this baseline.':'The marker is the first recorded announcement of the new role, not the exact moment the setting was changed. Unconfirmed intervals between roles are excluded, and each side is limited to its own role period. The latest run follows new RF announcements automatically; choose a historical run to keep viewing that comparison. Rates use measured collection or counter coverage.',
    `Radio counters use adjacent samples within one boot, at most ${data.sample_minutes} minutes apart. Resets, collection outages and boundary-spanning pairs are excluded. Bad reception percentage uses the increase in bad packets divided by the increase in all received packets; bad packets are already included in that total.`,
    'Only confirmed live LoRa observations from this collector count toward saved RF reception rates. Startup/backlog, MQTT and imported node-cache entries are excluded. SNR describes the received last hop. Counter and saved-packet rates measure different things.',
    'Unavailable means the stored samples cannot support that value. It is not zero. Counter hours may be shorter than connected hours. No radio configuration is changed and this page sends no automatic RF requests.'
   ])notes.append(el('p',text));body.append(notes);
   const controls=el('button','Open node controls');controls.type='button';controls.addEventListener('click',()=>document.getElementById('dashboard-tab-control')?.click());body.append(controls);
   body.append(el('p','Optional read-only RF checks can be run from Node control. Test traffic will appear among ordinary observations; use the same test method when comparing periods.','muted'));
   csv.href=`/api/receiver-performance?experiment=${encodeURIComponent(trial.value)}&hours=${windowSelect.value}&format=csv`;
  }
  async function load(){
   if(panel.hidden||busy)return false;busy=true;let selected=key();controller=new AbortController();const timer=setTimeout(()=>controller?.abort(),20000);status.textContent='Reading saved measurements…';
   try{
    const configResponse=await fetch('/api/receiver-performance/config',{cache:'no-store',signal:controller.signal});if(!configResponse.ok)throw Error('Role history unavailable');const current=await configResponse.json();if(selected!==key()||panel.hidden)return false;
    const chosen=trial.value;trial.replaceChildren();for(const [id,text] of [['latest','Latest observed role change · automatic'],...(current.experiments||[]).map(t=>[t.id,runLabel(t)])]){const option=el('option',text);option.value=id;trial.append(option);}trial.value=chosen==='latest'||current.experiments?.some(t=>t.id===chosen)?chosen:'latest';selected=key();
    if(!current.enabled)throw Error('No recorded role periods are available.');
    const r=await fetch(`/api/receiver-performance?experiment=${encodeURIComponent(trial.value)}&hours=${windowSelect.value}`,{cache:'no-store',signal:controller.signal});const result=await r.json();if(!r.ok)throw Error(result.error||'Measurements unavailable');if(selected!==key()||panel.hidden)return false;await window.RFRefresh?.ready({visible:()=>!panel.hidden});if(selected!==key()||panel.hidden)return false;data=result;loadedKey=selected;render();status.textContent=`Snapshot ${date(result.generated)} · refreshes each minute while this page is open`;return true;
   }
   catch(error){if(error.name!=='AbortError')status.textContent=(error.message||'Unable to refresh')+(data?' · previous results retained.':'');return {ok:false};}
   finally{clearTimeout(timer);busy=false;controller=null;if(queued&&!panel.hidden){queued=false;queueMicrotask(load);}}
  }
  function activate(){main.querySelectorAll('.dashboard-panel').forEach(p=>p.hidden=p!==panel);nav.querySelectorAll('[role=tab]').forEach(t=>{t.setAttribute('aria-selected',String(t===tab));t.tabIndex=t===tab?0:-1;});if(loadedKey!==key()||!data||Date.now()-Date.parse(data.generated)>45000)load();}
  tab.addEventListener('click',activate);
  nav.addEventListener('click',event=>{if(event.target.closest('[role=tab]')!==tab){panel.hidden=true;controller?.abort();}});
  for(const s of [trial,windowSelect])s.addEventListener('change',()=>{controller?.abort();loadedKey=null;csv.removeAttribute('href');if(busy)queued=true;else load();});
  window.RFRefresh?.every('performance',load,60000,{label:'Receiver performance'});
  if(new URLSearchParams(location.hash.slice(1)).get('view')==='performance')tab.click();
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
