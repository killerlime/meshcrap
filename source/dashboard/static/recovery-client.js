/* Bound read requests. Never retry or replay a message, setting, or radio action. */
(() => {
 const originalFetch=window.fetch.bind(window);
 window.fetch=async function(input, options={}){
   const url=new URL(input instanceof Request ? input.url : input, location.href);
   const method=String(options.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
   if(url.origin!==location.origin || !url.pathname.startsWith('/api/') || method!=='GET')return originalFetch(input,options);
   const callerSignal=options.signal || (input instanceof Request ? input.signal : null);
   const deadline=AbortSignal.timeout(15000);
   let signal=deadline;
   if(callerSignal){
     if(AbortSignal.any)signal=AbortSignal.any([callerSignal,deadline]);
     else {
       const controller=new AbortController(),cancel=()=>controller.abort();
       const cleanup=()=>{callerSignal.removeEventListener('abort',cancel);deadline.removeEventListener('abort',cancel);};
       controller.signal.addEventListener('abort',cleanup,{once:true});
       callerSignal.addEventListener('abort',cancel,{once:true});deadline.addEventListener('abort',cancel,{once:true});
       if(callerSignal.aborted||deadline.aborted)cancel();
       signal=controller.signal;
     }
   }
     // Keep the deadline attached through response-body consumption, not just
     // response headers. A stalled JSON body must not freeze a page forever.
     const response=await originalFetch(input,{...options,signal,cache:'no-store'});
     // A conditional reader handles 304 using its retained response body.
     if(!response.ok&&response.status!==304)throw new Error(`Dashboard read unavailable (${response.status})`);
     return response;
 };
})();

/* Share only passive dashboard reads. Radio controls and private messages never
   enter this short-lived, bounded cache. Each caller receives its own object. */
(() => {
 const allowed=new Set(['/api/summary','/api/noc','/api/insights','/api/map','/api/rf-health-hourly']);
 const entries=new Map(),maxEntries=24,maxAge=5000;
 window.DashboardReads={async json(path){
   const url=new URL(path,location.href);
   if(url.origin!==location.origin||!allowed.has(url.pathname))throw new Error('Unsupported shared dashboard read');
   const key=url.pathname+url.search;
   let entry=entries.get(key);
   if(!entry||(!entry.pending&&Date.now()-entry.finished>=maxAge)){
     if(!entry&&entries.size>=maxEntries){
       const completed=[...entries].find(([,value])=>!value.pending);
       if(completed)entries.delete(completed[0]);
       else {
         await Promise.race([...entries.values()].map(value=>value.promise.catch(()=>null)));
         return window.DashboardReads.json(path);
       }
     }
     entry={pending:true,finished:0};
     entry.promise=(async()=>{
       const response=await window.fetch(key,{signal:AbortSignal.timeout(15000)});
       if(!response.ok)throw new Error(`Dashboard read unavailable (${response.status})`);
       return response.json();
     })().then(data=>{entry.pending=false;entry.finished=Date.now();return data;},error=>{
       if(entries.get(key)===entry)entries.delete(key);
       throw error;
     });
     entries.set(key,entry);
   }
   return structuredClone(await entry.promise);
 }};
})();
