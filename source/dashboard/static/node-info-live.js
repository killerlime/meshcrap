/* Fast, indexed metadata reads only. Never sends radio or administration requests. */
(() => {
 'use strict';
 if(window.NodeInfoLive)return;
 const latest=new Map(),fields=['node_id','long_name','short_name','hw_model','role','node_updated_at'];
 let cursor=null,timer=null,running=false,failures=0,details=null,dirtyRows=false,dirtyMap=false,newNodes=false;
 const activeScope=()=>['overview','nodes','map'].find(id=>typeof dashboardPanelVisible==='function'&&dashboardPanelVisible(id))||(document.getElementById('telemetryDrawer')?.open?'nodes':null);
 const enabled=()=>!document.hidden&&navigator.onLine!==false&&!!activeScope()&&!window.RFRefresh?.paused?.(activeScope());
 const signature=n=>JSON.stringify(fields.slice(0,-1).map(k=>n[k]??null));
 function decorateNode(node){
  const update=latest.get(node?.node_id);
  if(update&&(!node.node_updated_at||Date.parse(update.node_updated_at)>=Date.parse(node.node_updated_at)))
   for(const key of fields)node[key]=update[key];
  return node;
 }
 function patchFlyout(update){
  if(!details||details.node_id!==update.node_id||!document.getElementById('telemetryDrawer')?.open)return;
  decorateNode(details);
  const heading=document.getElementById('telemetryNodeName'),badge=document.getElementById('telemetryOwnerBadge');
  if(heading){heading.textContent=details.site_name||details.long_name||details.short_name||details.node_id;if(badge)heading.prepend(badge);}
  const subtitle=document.getElementById('telemetryNodeSubtitle');
  if(subtitle)subtitle.textContent=[details.site_hardware||(details.hw_model&&String(details.hw_model).replaceAll('_',' ')),details.role].filter(Boolean).join(' • ');
  const card=[...document.querySelectorAll('[data-node-info-identity]')].find(n=>n.dataset.nodeInfoIdentity===update.node_id);
  if(!card)return;
  const values={'Node ID':details.node_id,'Short name':details.short_name,'Long name':details.long_name,'Reported hardware':details.hw_model,'Role':details.role,
   'Node record updated':Number.isFinite(Date.parse(details.node_updated_at))?new Date(details.node_updated_at).toLocaleString():null};
  for(const [key,value] of Object.entries(values)){
   if(value==null)continue;
   let row=[...card.querySelectorAll('[data-metric-field]')].find(n=>n.dataset.metricField===key);
   if(!row){row=document.createElement('div');row.className='telemetry-row';row.dataset.metricField=key;const label=document.createElement('span'),valueNode=document.createElement('strong');label.textContent=key;row.append(label,valueNode);card.append(row);}
   row.querySelector('strong').textContent=String(value);
  }
 }
 function accept(updates){
  let changed=false;
  for(const value of updates){
   if(!/^![0-9a-f]{8}$/.test(value.node_id||''))continue;
   const previous=latest.get(value.node_id);
   if(previous&&Number(previous.event_id)>Number(value.event_id))continue;
   latest.set(value.node_id,value);
   if(previous&&signature(previous)===signature(value))continue;
   changed=true;patchFlyout(value);
   if(typeof nodeRows!=='undefined'){
    const row=nodeRows.find(n=>n.node_id===value.node_id||n.from_num===value.node_num);
    if(row){
     decorateNode(row);row.node=row.long_name||row.short_name||row.node_id;
     const owned=(row.short_name||'').trim().toUpperCase().startsWith('@@NODE_PREFIX@@');
     if('is_meshcrap' in row)row.is_meshcrap=owned;
     if(typeof nodeType==='function')row.node_type=nodeType(row);
    }else newNodes=true;
   }
   if(typeof selectedNode!=='undefined'&&selectedNode===value.node_id){const title=document.getElementById('detailname');if(title)title.textContent=value.long_name||value.short_name||value.node_id;}
  }
  // Bound overlays to current recently advertised identities, not a second history.
  while(latest.size>1000)latest.delete(latest.keys().next().value);
  if(changed){dirtyRows=true;dirtyMap=true;if(typeof mapResponses!=='undefined')mapResponses.delete('/api/map');if(typeof lastMapNodes!=='undefined')lastMapNodes=null;}
 }
 async function flush(){
  const scope=activeScope();if(!enabled()||!window.RFRefresh?.allowed?.(scope))return;
  if(dirtyRows&&scope==='nodes'&&typeof renderNodeTable==='function'){renderNodeTable();dirtyRows=false;}
  if(newNodes&&(scope==='nodes'||scope==='overview')&&typeof loadSummary==='function'){
   const revision=cursor;newNodes=false;
   try{if(await loadSummary({immediate:true,nodeInfoRevision:revision})===false)newNodes=true;}catch{newNodes=true;}
  }
  if(dirtyMap&&scope==='map'&&typeof loadMap==='function'){
   dirtyMap=false;
   try{if(await loadMap()===false)dirtyMap=true;}catch{dirtyMap=true;}
  }
 }
 function schedule(ms=1000){clearTimeout(timer);timer=setTimeout(tick,ms);}
 async function tick(){
  if(running)return;
  if(!enabled()){schedule();return;}
  running=true;let delay=1000;
  try{
   const url='/api/node-info/updates'+(cursor===null?'':'?after='+cursor);
   const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(5000)});
   if(!response.ok)throw Error('NodeInfo updates unavailable');
   const data=await response.json();
   if(!Number.isSafeInteger(data.cursor)||data.cursor<0||!Array.isArray(data.nodes))throw Error('Invalid NodeInfo updates');
   cursor=data.cursor;failures=0;
   if(enabled()){accept(data.nodes);await flush();}
   // If hidden during a read, resume from a fresh metadata snapshot instead of losing changes.
   else cursor=null;
   if(data.more)delay=0;
  }catch{failures++;delay=Math.min(30000,1000*2**Math.min(failures,5));}
  finally{running=false;schedule(delay);}
 }
 window.NodeInfoLive={decorateNode,accept,rememberDetails:node=>{details=decorateNode(node);},check:tick};
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)schedule(0);});
 window.addEventListener('online',()=>schedule(0));
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',()=>schedule(0),{once:true});else schedule(0);
})();
