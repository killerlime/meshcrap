(() => {
 'use strict';
 const key='meshcrap-console-appearance',modeKey='meshcrap-console-mode',migrationKey='meshcrap-radio-bench-v1';
 const palettes={bench:'Radio bench',mesh:'Forest',slate:'Slate',midnight:'Ocean',plum:'Plum',amber:'Amber',neon:'Neon'};
 const read=k=>{try{return localStorage.getItem(k);}catch{return null;}};
 let current=Object.hasOwn(palettes,read(key))?read(key):'bench',mode=read(modeKey)==='light'?'light':'dark';
 if(read(migrationKey)!=='1'){
  current='bench';
  try{localStorage.setItem(key,current);localStorage.setItem(migrationKey,'1');}catch{}
 }
 function chartColors(instance,doc){
  const light=doc.documentElement.dataset.mode==='light',text=light?'#46546a':'#b8c3d2',border=light?'#cbd3dd':'#364456';
  const legend=instance.options.plugins?.legend;
  if(legend&&legend.labels)legend.labels.color=text;
  for(const scale of Object.values(instance.options.scales||{})){
   if(scale.ticks)scale.ticks.color=text;
   if(scale.grid)scale.grid.color=border;
   if(scale.title)scale.title.color=text;
  }
 }
 function paint(doc){
  doc.documentElement.classList.add('radio-bench');
  doc.documentElement.dataset.appearance=current;doc.documentElement.dataset.mode=mode;
  const meta=doc.querySelector('meta[name="theme-color"]');if(meta)meta.content=mode==='light'?'#f5f7fa':'#10151c';
  const chart=doc.defaultView?.Chart;
  if(chart){
   chart.defaults.color=mode==='light'?'#46546a':'#b8c3d2';chart.defaults.borderColor=mode==='light'?'#cbd3dd':'#364456';
   if(chart.defaults.plugins?.legend?.labels)chart.defaults.plugins.legend.labels.color=chart.defaults.color;
   if(typeof chart.register==='function'&&!chart.$radioBenchThemeRegistered){
    chart.register({id:'radioBenchTheme',beforeUpdate(instance){chartColors(instance,instance.canvas?.ownerDocument||doc);}});
    chart.$radioBenchThemeRegistered=true;
   }
   for(const instance of Object.values(chart.instances||{})){chartColors(instance,doc);instance.update('none');}
  }
 }
 paint(document);
 function stylesheet(doc,id,href){
  let css=doc.getElementById(id)||doc.querySelector('link[href^="'+href.split('?')[0]+'"]');
  if(!css){css=doc.createElement('link');css.rel='stylesheet';}
  css.id=id;
  if(css.getAttribute('href')!==href)css.setAttribute('href',href);
  if(!css.parentNode)doc.head.append(css);
  return css;
 }
 function styleFrame(frame){
  try{
   const doc=frame.contentDocument;if(!doc||frame.contentWindow.location.origin!==location.origin)return;
   const appearance=stylesheet(doc,'console-appearance','/static/appearance.css?v=modes-1');
   const bench=stylesheet(doc,'radio-bench-style','/static/radio-bench.css?v=20261124-1');
   if(!(appearance.compareDocumentPosition(bench)&Node.DOCUMENT_POSITION_FOLLOWING))doc.head.append(bench);
   paint(doc);
  }catch{}
 }
 function apply(persist){paint(document);const palette=document.getElementById('appearanceSelect'),select=document.getElementById('appearanceMode');if(palette)palette.value=current;if(select)select.value=mode;if(persist)try{localStorage.setItem(key,current);localStorage.setItem(modeKey,mode);}catch{}document.querySelectorAll('iframe').forEach(styleFrame);}
 function init(){
  const showPicker=document.documentElement.dataset.appearancePicker!=='off';
  let picker=showPicker?document.querySelector('header .appearance-picker'):null;
  const header=showPicker?document.querySelector('header'):null;
  if(!picker&&header){picker=document.createElement('div');picker.className='appearance-picker';header.append(picker);}
  if(picker){
   picker.replaceChildren();
   const add=(label,id,options,value,change)=>{const wrap=document.createElement('label');wrap.htmlFor=id;wrap.textContent=label;const select=document.createElement('select');select.id=id;for(const [key,text] of Object.entries(options)){const option=document.createElement('option');option.value=key;option.textContent=text;select.append(option);}select.value=value;select.addEventListener('change',()=>{change(select.value);apply(true);});wrap.append(select);picker.append(wrap);};
   add('Mode','appearanceMode',{dark:'Dark',light:'Light'},mode,value=>mode=value);
   add('Colors','appearanceSelect',palettes,current,value=>current=value);
   const note=document.createElement('small');note.textContent='Saved in this browser';picker.append(note);
  }
  const watch=frame=>{if(frame.dataset.appearanceWatched)return;frame.dataset.appearanceWatched='1';frame.addEventListener('load',()=>styleFrame(frame));styleFrame(frame);};
  document.querySelectorAll('iframe').forEach(watch);
  new MutationObserver(changes=>changes.forEach(change=>change.addedNodes.forEach(node=>{if(node.nodeType!==1)return;if(node.tagName==='IFRAME')watch(node);node.querySelectorAll('iframe').forEach(watch);}))).observe(document.body,{childList:true,subtree:true});
  window.addEventListener('storage',event=>{if([key,modeKey].includes(event.key)){current=Object.hasOwn(palettes,read(key))?read(key):'bench';mode=read(modeKey)==='light'?'light':'dark';apply(false);}});
  apply(false);
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
