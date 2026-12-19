(() => {
 'use strict';
 const form=document.getElementById('wizard'),status=document.getElementById('status'),code=document.getElementById('setupCode'),panes=[...form.querySelectorAll('[data-step]')];
 let token=new URLSearchParams(location.hash.slice(1)).get('token')||'',step=0,preview=null,busy=false;
 if(location.hash)history.replaceState(null,'',location.pathname);
 code.value=token;
 async function api(path,body){
  const response=await fetch('/api/'+path,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined,cache:'no-store',signal:AbortSignal.timeout(15000)});
  const data=await response.json();if(!response.ok)throw Error(data.error||'Setup request failed');return data;
 }
 function reveal(){
  form.querySelector('[data-radio-fields]').hidden=form.elements.radio_mode.value==='none';
  form.querySelector('[data-private-fields]').hidden=form.elements.access_mode.value!=='private';
  form.querySelector('[data-secondary-fields]').hidden=!form.elements.secondary_enabled.checked;
  form.querySelector('[data-sniffer-fields]').hidden=!form.elements.rf_sniffer_enabled.checked;
 }
 function show(n){step=n;panes.forEach((p,i)=>p.hidden=i!==step);document.querySelectorAll('#progress li').forEach((p,i)=>i===step?p.setAttribute('aria-current','step'):p.removeAttribute('aria-current'));document.getElementById('back').hidden=step===0;document.getElementById('next').hidden=step===panes.length-1;document.getElementById('finish').hidden=step!==panes.length-1;status.textContent='';panes[step].querySelector('legend')?.scrollIntoView({block:'nearest'});}
 function values(){const result={};for(const field of form.elements){if(!field.name)continue;result[field.name]=field.type==='checkbox'?field.checked:field.value;}return result;}
 function review(settings){
  const target=document.getElementById('review'),dl=document.createElement('dl');target.replaceChildren(dl);
  const rows=[['Dashboard',settings.app_title],['Data folder',settings.data_dir],['Time zone',settings.timezone],['Primary receiver',settings.radio_host?settings.radio_host+':'+settings.radio_port+' · '+settings.receiver_id:'Not configured'],['Dashboard access',settings.bind_host==='127.0.0.1'?'This server only':'Explicit private networks: '+settings.allowed_networks.join(', ')],['Dashboard port',settings.web_port],['Second receiver',settings.secondary_enabled?settings.secondary_label+' · '+settings.secondary_receiver_id:'Off'],['RF sniffer view',settings.rf_sniffer_enabled?settings.rf_sniffer_url:'Off'],['Controls and public forwarding','Off']];
  for(const [label,value]of rows){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=String(value);dl.append(dt,dd);}
 }
 async function locked(action){if(busy)return;busy=true;document.querySelectorAll('button').forEach(b=>b.disabled=true);try{await action();}catch(error){status.textContent=error.message;}finally{busy=false;document.querySelectorAll('button').forEach(b=>b.disabled=false);}}
 document.getElementById('unlock').onclick=()=>locked(async()=>{token=code.value.trim();const data=await api('start');for(const [key,value]of Object.entries(data.defaults)){const field=form.elements.namedItem(key);if(field){if(field.type==='checkbox')field.checked=value===true;else field.value=String(value);}}document.getElementById('claim').hidden=true;form.hidden=false;reveal();show(0);});
 document.getElementById('back').onclick=()=>show(Math.max(0,step-1));
 document.getElementById('next').onclick=()=>locked(async()=>{
  for(const field of panes[step].querySelectorAll('input,select')){if(field.closest('[hidden]'))continue;if(!field.reportValidity())return;}
  if(step===panes.length-2){const data=await api('preview',values());preview=data.preview_id;review(data.settings);}show(Math.min(panes.length-1,step+1));
 });
 form.oninput=()=>{preview=null;reveal();};
 form.onsubmit=event=>{event.preventDefault();if(step<panes.length-1){document.getElementById('next').click();return;}locked(async()=>{if(!preview)throw Error('Go back and review the configuration before saving.');await api('finish',{preview_id:preview});form.hidden=true;document.getElementById('complete').hidden=false;status.textContent='';token='';code.value='';});};
 reveal();
 if(token)document.getElementById('unlock').click();
})();
