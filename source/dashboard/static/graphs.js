(() => {
 'use strict';
 function init(){
  const nav=document.getElementById('dashboardTabs'),main=document.querySelector('main');if(!nav||!main)return;
  const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  const tab=el('button','Graphs');tab.type='button';tab.id='dashboard-tab-graphs';tab.setAttribute('role','tab');tab.setAttribute('aria-controls','dashboard-panel-graphs');tab.setAttribute('aria-selected','false');tab.tabIndex=-1;
  const panel=el('section',null,'dashboard-panel');panel.id='dashboard-panel-graphs';panel.hidden=true;panel.setAttribute('role','tabpanel');panel.setAttribute('aria-labelledby',tab.id);
  const intro=el('section',null,'card'),status=el('p','Open to load graphs.');status.setAttribute('role','status');intro.append(el('h2','Graphs'),el('p','Reception · recorded LNA changes'),status);panel.append(intro);
  const controls=el('div'),mode=el('select'),group=el('select');mode.id='graphsDeviceMode';group.id='graphsNodeGroup';for(const [value,label] of [['ALL','All device modes'],['UNKNOWN','Unknown mode']]){const o=el('option',label);o.value=value;mode.append(o);}for(const [value,label] of [['all','All nodes'],['only_local','Local only'],['exclude_local','Exclude Local']]){const o=el('option',label);o.value=value;group.append(o);}const ml=el('label','Device mode '),gl=el('label','Nodes ');ml.htmlFor=mode.id;gl.htmlFor=group.id;group.title='Local nodes: long or short name starts with the configured prefix';controls.style.cssText='display:flex;flex-wrap:wrap;gap:12px;align-items:center';controls.append(ml,mode,gl,group);intro.append(controls,el('p','Latest known mode and names; channel-health readings stay HQ-wide.'));try{const saved=JSON.parse(localStorage.getItem('rf.graphFilters')||'{}');if(saved.mode&&/^[A-Z][A-Z0-9_]{0,49}$/.test(saved.mode)&&!Array.from(mode.options).some(o=>o.value===saved.mode)){const o=el('option',saved.mode);o.value=saved.mode;mode.append(o);}mode.value=saved.mode||'ALL';group.value=['all','only_local','exclude_local'].includes(saved.group)?saved.group:'all';}catch(_){}
  const charts=[],colors=['#7bcaff','#f2c94c','#d8abf4'];
  const groups=[['Unique nodes heard each hour',[['unique_nodes','Unique nodes'],['direct_nodes','Direct-heard nodes'],['packets_per_node_hour','Packets / node / observed hr']]],['Reception',[['packets_per_observed_hour','Packets / observed hr'],['direct_per_observed_hour','Direct / observed hr'],['unique_nodes','Unique nodes']]],['Signal',[['median_snr','Median SNR (dB)'],['p10_snr','P10 SNR (dB)']]],['Channel activity & bad packets',[['channel_utilization','Channel utilization %'],['rx_bad_share_pct','RX bad share %'],['air_util_tx','Air utilization TX %']]]];
  for(const [title,fields] of groups){const card=el('section',null,'card'),wrap=el('div'),canvas=el('canvas');wrap.style.cssText='height:340px;min-width:0';canvas.setAttribute('role','img');canvas.setAttribute('aria-label',title+' over time');wrap.append(canvas);card.append(el('h3',title));if(title.startsWith('Unique'))card.append(el('p','Hourly unique nodes and direct-heard subset. Packets/node shows traffic intensity. Hourly counts overlap.'));card.append(wrap);panel.append(card);charts.push({canvas,fields,chart:null,nodeFocus:title.startsWith('Unique')});}
  const correlations=el('section',null,'card'),summary=el('p'),table=el('table'),head=el('thead'),tr=el('tr'),body=el('tbody');for(const t of ['Compare','LNA','r','Paired hours'])tr.append(el('th',t));head.append(tr);table.append(head,body);const scroller=el('div');scroller.style.overflowX='auto';scroller.append(table);
  correlations.append(el('h3','Relationships to explore'),summary,scroller,el('p','r: −1 = opposite movement, +1 = similar movement. Association does not prove a cause or reachability. Traffic, weather and relay changes may affect both.'));
  const details=el('details'),hourly=el('div'),hourTable=el('table'),hourHead=el('thead'),hourTr=el('tr'),hourBody=el('tbody');for(const label of ['Hour','LNA','Observed min','Packets / hr','Direct / hr','Nodes','Use'])hourTr.append(el('th',label));hourHead.append(hourTr);hourTable.append(hourHead,hourBody);hourly.style.cssText='overflow:auto;max-height:380px';hourly.append(hourTable);details.append(el('summary','Hourly data & exclusions'),hourly);panel.append(correlations,details);main.append(panel);nav.append(tab);
  let inFlight=null;
  const definitions=[['Unique nodes ↔ signal','unique_nodes','median_snr'],['Direct reception ↔ signal','direct_per_observed_hour','median_snr'],['Channel utilization ↔ bad packets','channel_utilization','rx_bad_share_pct'],['Unique nodes ↔ reception rate','unique_nodes','packets_per_observed_hour']];
  function render(data){
   const points=data.timeline.map(r=>({...r,packets_per_node_hour:window.RFGraphMath.nodeIntensity(r)}));if(points.length&&Date.parse(data.generated)>Date.parse(points.at(-1).hour))points.push({hour:data.generated,comparison_eligible:false});
   const eligible=data.timeline.filter(r=>r.comparison_eligible===true);
   const selectedMode=mode.value;mode.replaceChildren();for(const value of ['ALL',...new Set([...(data.device_modes||[]),'UNKNOWN',selectedMode].filter(v=>v!=='ALL'))]){const o=el('option',value==='ALL'?'All device modes':value);o.value=value;mode.append(o);}mode.value=selectedMode;
   status.textContent=data.hours+'h window · '+(data.device_mode==='ALL'?'all modes':data.device_mode)+' · '+group.selectedOptions[0].textContent+' · '+eligible.length+' eligible hours · updated '+new Date(data.generated).toLocaleString(undefined,{timeZoneName:'short'});
   summary.textContent='Completed eligible hours · ON/OFF compared separately · at least 12 pairs. Node count and packet rate share traffic.';
   for(const item of charts){const datasets=item.fields.map(([key,label],i)=>({label,data:points.map(r=>r.comparison_eligible===true&&typeof r[key]==='number'?r[key]:null),borderColor:key==='unique_nodes'?colors[2]:key==='packets_per_node_hour'?colors[0]:colors[i],backgroundColor:key==='unique_nodes'?colors[2]:key==='packets_per_node_hour'?colors[0]:colors[i],borderWidth:2,pointRadius:2,borderDash:i===1?[6,3]:i===2?[2,3]:[],spanGaps:false,yAxisID:item.nodeFocus?(key==='packets_per_node_hour'?'intensity':'y'):(key==='unique_nodes'?'nodes':'y')}));const chartData={labels:points.map(r=>new Date(r.hour).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric'})),datasets};
    if(item.chart){item.chart.data=chartData;item.chart.options.plugins.lnaSwitches.timestamps=points.map(r=>r.hour);item.chart.options.plugins.tooltip.callbacks.title=items=>points[items[0]?.dataIndex]?new Date(points[items[0].dataIndex].hour).toLocaleString(undefined,{timeZoneName:'short'}):'';item.chart.update('none');}
    else item.chart=new Chart(item.canvas,{type:'line',data:chartData,options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:'index',intersect:false},plugins:{lnaSwitches:{timestamps:points.map(r=>r.hour)},legend:{labels:{color:'#b8c9bf'}},tooltip:{callbacks:{title:items=>points[items[0]?.dataIndex]?new Date(points[items[0].dataIndex].hour).toLocaleString(undefined,{timeZoneName:'short'}):''}}},scales:{x:{ticks:{maxTicksLimit:7,maxRotation:0,color:'#b8c9bf'}},y:{beginAtZero:item.fields[0][0]!=='median_snr',ticks:{color:'#b8c9bf'},title:{display:true,text:item.nodeFocus?'Unique nodes':item.fields[0][0]==='packets_per_observed_hour'?'Packets / observed hour':item.fields[0][0]==='median_snr'?'SNR (dB)':'Percent',color:'#b8c9bf'}},...(item.nodeFocus?{intensity:{position:'right',beginAtZero:true,grid:{drawOnChartArea:false},title:{display:true,text:'Packets / node / observed hr',color:colors[0]},ticks:{color:colors[0]}}}:item.fields.some(([key])=>key==='unique_nodes')?{nodes:{position:'right',beginAtZero:true,grid:{drawOnChartArea:false},title:{display:true,text:'Unique nodes',color:colors[2]},ticks:{color:colors[2]}}}:{})}}});
   }
   body.replaceChildren();for(const [title,x,y] of definitions)for(const state of ['OFF','ON']){const pairs=eligible.filter(r=>r.lna_state===state).map(r=>[r[x],r[y]]),result=window.RFGraphMath.pearson(pairs),row=el('tr');for(const v of [title,state,result.r==null?'Insufficient / constant data':result.r.toFixed(2),result.n])row.append(el('td',String(v)));body.append(row);}
   hourBody.replaceChildren();for(const r of data.timeline){const row=el('tr');for(const v of [new Date(r.hour).toLocaleString(undefined,{timeZoneName:'short'}),r.lna_state,r.observed_minutes,r.packets_per_observed_hour==null?'—':r.packets_per_observed_hour.toFixed(1),r.direct_per_observed_hour==null?'—':r.direct_per_observed_hour.toFixed(1),r.unique_nodes??'—',r.comparison_eligible?'Included':(r.exclusion_reasons||[]).join(', ')||'Excluded'])row.append(el('td',String(v)));hourBody.append(row);}
   if(!eligible.length)status.textContent+=' · no eligible observations; gaps remain blank';
  }
  function selectedPath(){let path='/api/rf-health-hourly?hours='+(window.getDashboardHours?.()||24);if(mode.value!=='ALL')path+='&device_mode='+encodeURIComponent(mode.value);if(group.value!=='all')path+='&node_group='+encodeURIComponent(group.value);return path;}
  async function read(path){const response=await fetch(path,{signal:AbortSignal.timeout(15000)});if(!response.ok)throw Error('HTTP '+response.status);return response.json();}
  function load(){
   if(panel.hidden||document.hidden)return Promise.resolve(false);
   if(inFlight)return inFlight;
   if(navigator.onLine===false){status.textContent='Offline. Previous graphs remain visible.';return Promise.resolve(false);}
   inFlight=(async()=>{
    while(!panel.hidden&&!document.hidden){
     const path=selectedPath();status.textContent='Loading graphs…';
     try{
      const [data,state]=await Promise.all([window.DashboardReads?window.DashboardReads.json(path):read(path),read('/api/lna-experiment')]);
      if(panel.hidden||document.hidden)return false;
      // Filters can change while either the data or annotation request is pending.
      if(path!==selectedPath())continue;
      window.LnaSwitches?.update(state.transitions||[]);render(data);return true;
     }catch(e){
      if(panel.hidden||document.hidden)return false;
      if(path!==selectedPath())continue;
      status.textContent='Could not refresh. Previous graphs remain visible.';throw e;
     }
    }
    return false;
   })().finally(()=>{inFlight=null;});
   return inFlight;
  }
  const loadFromControl=()=>{load().catch(()=>{});};
  tab.addEventListener('click',()=>{main.querySelectorAll('.dashboard-panel').forEach(p=>p.hidden=p!==panel);nav.querySelectorAll('[role=tab]').forEach(b=>{b.setAttribute('aria-selected',String(b===tab));b.tabIndex=b===tab?0:-1;});loadFromControl();});nav.addEventListener('click',e=>{if(e.target.closest('[role=tab]')!==tab)panel.hidden=true;});
  for(const filter of [mode,group])filter.addEventListener('change',()=>{try{localStorage.setItem('rf.graphFilters',JSON.stringify({mode:mode.value,group:group.value}));}catch(_){}loadFromControl();});
  window.addEventListener('dashboard:time-window',loadFromControl);window.RFRefresh?.every('graphs',load,120000,{label:'Graphs'});
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
