const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('source/dashboard/static/coverage-area-nav.js','utf8');
class Element{
 constructor(tag,text=''){this.tagName=tag;this.ownText=text;this.children=[];this.parentElement=null;this.listeners={};this.attributes={};this.className='';this.value='';this.style={};this.hidden=false;this.checked=false;this.classList={remove:name=>{this.className=this.className.split(' ').filter(v=>v!==name).join(' ');}};}
 get textContent(){return this.ownText+this.children.map(n=>n.textContent).join('');}set textContent(value){this.ownText=value;this.children.forEach(n=>n.parentElement=null);this.children=[];}
 append(...items){for(const item of items){item.remove();this.children.push(item);item.parentElement=this;}}
 before(...items){const parent=this.parentElement;for(const item of items){item.remove();parent.children.splice(parent.children.indexOf(this),0,item);item.parentElement=parent;}}
 remove(){if(this.parentElement){const children=this.parentElement.children;children.splice(children.indexOf(this),1);this.parentElement=null;}}
 replaceChildren(...items){for(const child of [...this.children])child.remove();this.append(...items);}
 setAttribute(key,value){this.attributes[key]=value;if(key==='hidden')this.hidden=true;}
 matches(selector){if(selector.startsWith('.'))return this.className.split(' ').includes(selector.slice(1));const attribute=selector.match(/^(\w+)\[(\w+)="([^"]+)"\]$/);return attribute?this.tagName===attribute[1]&&this.attributes[attribute[2]]===attribute[3]:this.tagName===selector;}
 closest(selector){for(let n=this;n;n=n.parentElement)if(n.matches(selector))return n;return null;}
 querySelectorAll(selector){return this.children.flatMap(child=>[...(child.matches(selector)?[child]:[]),...child.querySelectorAll(selector)]);}
 querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
 addEventListener(name,fn){(this.listeners[name]??=[]).push(fn);}
 fire(name){for(const fn of this.listeners[name]||[])fn({target:this});}
 click(){this.fire('click');}
}
function harness(saved){
 const root=new Element('main'),panel=new Element('section');panel.id='dashboard-panel-map';root.append(panel);
 const make=(tag,text,id)=>Object.assign(new Element(tag,text),id?{id}:{});
 const summary=make('div');summary.className='card';const picker=make('section'),area=make('select','','coverageArea');area.value='example-area';area.setAttribute('onchange','changeCoverageArea()');picker.append(area);summary.append(picker,make('h2','Example area Coverage'));
 const mapCard=make('div');mapCard.className='card';mapCard.append(make('h2','Mesh Map'));
 const fitButtons={};for(const handler of ['focusCoverageArea()','focusReceiverMap()','fitLocatedNodes()']){const button=make('button',handler);button.setAttribute('onclick',handler);fitButtons[handler]=button;mapCard.append(button);}
 const regions=make('details','Coverage regions');mapCard.append(regions);
 const legacy={};for(const id of ['showAllNodes','showCoverage','showRangeRings']){const label=make('label',id),input=make('input','',id);label.append(input);mapCard.append(label);legacy[id]=input;}
 const legend=make('div');legend.className='map-legend';legend.append(make('span','■ Proven'));const oldTestedLabel=make('label','Tested cells only'),tested=make('input','','testedCoverageOnly');oldTestedLabel.append(tested);legend.append(oldTestedLabel);mapCard.append(legend,make('div','','meshmap'));legacy.testedCoverageOnly=tested;
 const survey=make('button','','dashboard-tab-survey');let visits=0;survey.addEventListener('click',()=>visits++);root.append(survey);panel.append(summary,mapCard);
 const get=id=>{const walk=n=>n.id===id?n:n.children.map(walk).find(Boolean);return walk(root)||null;};
 let stores=[],renders=0,reads=0,rings=0,events=[];const timers=new Map();let timerId=0;
 const context={document:{readyState:'complete',getElementById:get,createElement:tag=>make(tag)},localStorage:{getItem:()=>saved,setItem:(key,value)=>stores.push(JSON.parse(value))},Event:class{constructor(type){this.type=type}},window:{dispatchEvent:event=>events.push(event.type)},renderCoverageLayer:()=>renders++,loadMap:async()=>{reads++;return true;},renderRangeRings:()=>rings++,setTimeout:fn=>{timers.set(++timerId,fn);return timerId;},clearTimeout:id=>timers.delete(id),Promise};
 vm.runInNewContext(source,context);
 return {root,panel,summary,mapCard,area,legacy,fitButtons,get,stores,events,context,flush(){const calls=[...timers.values()];timers.clear();calls.forEach(fn=>fn());},counts:()=>({renders,reads,rings,visits})};
}
const first=harness('{}');
assert.equal(first.get('coverageArea'),first.area,'area selector remains the existing node');
assert.equal(first.area.attributes.onchange,'changeCoverageArea()');assert.equal(first.area.value,'example-area');
assert.equal(first.get('coverageCellFilter').value,'observed');assert.equal(first.get('mapNodeScope').value,'all');assert.equal(first.get('showSurveyRoute').checked,false);
assert.equal(first.legacy.showCoverage.checked,true);assert.equal(first.legacy.testedCoverageOnly.closest('.coverage-legacy-controls').hidden,true);
assert.equal(first.mapCard.querySelector('button[onclick="focusCoverageArea()"]'),first.fitButtons['focusCoverageArea()'],'Fit area retains its existing handler');
assert(first.mapCard.textContent.includes('Coverage: last 30 days'));assert(first.mapCard.textContent.includes('not guaranteed two-way coverage'));assert(!first.mapCard.textContent.includes('Tested cells only'));
assert.equal(first.get('mapSelectionStatus').attributes.role,'status');assert(first.get('mapNodeCount'));assert(first.get('mapCellCount'));
const clearButton=first.mapCard.querySelectorAll('button').find(b=>b.textContent==='Clear search'),resetButton=first.mapCard.querySelectorAll('button').find(b=>b.textContent==='Reset filters');
assert.equal(clearButton.parentElement,first.get('mapNodeSearch').parentElement,'clear search shares the input row');assert.equal(clearButton.closest('label'),null,'clear button is outside the input label');
assert.equal(first.mapCard.querySelector('.coverage-map-search').querySelector('label').htmlFor,'mapNodeSearch','search retains its accessible label');
assert(resetButton.closest('.coverage-map-area-row'),'reset shares the area actions row');assert.equal(first.mapCard.querySelector('.coverage-map-filter-actions'),null,'no separate actions row');
assert.equal(first.get('mapSelectionStatus').parentElement,first.mapCard.querySelector('.coverage-map-scope').parentElement,'scope and counts share a wrapping row');
const cells=first.get('coverageCellFilter');cells.value='off';cells.fire('change');assert.equal(first.legacy.showCoverage.checked,false);assert.equal(first.counts().renders,1);
const search=first.get('mapNodeSearch');search.value='Alpha';search.fire('input');search.value='Alpha 2';search.fire('input');assert.equal(first.counts().reads,0);first.flush();assert.equal(first.counts().reads,1,'typing is debounced');
first.get('mapNodeScope').value='sites';first.get('mapNodeScope').fire('change');assert.equal(first.legacy.showAllNodes.checked,false);
const trip=first.get('showSurveyRoute');trip.checked=true;trip.fire('change');assert.equal(first.stores.at(-1).trip,true);assert.equal(first.events.at(-1),'dashboard:map-layers');
first.mapCard.querySelectorAll('button').find(b=>b.textContent==='Choose trip').click();assert.equal(first.counts().visits,1);
first.mapCard.querySelectorAll('button').find(b=>b.textContent==='Reset filters').click();assert.equal(cells.value,'observed');assert.equal(search.value,'');assert.equal(trip.checked,false);assert.equal(first.area.value,'example-area');
assert.equal(first.counts().rings,1);assert.equal(first.get('mapNodeScope').value,'all');
vm.runInNewContext(source,first.context);assert.equal(first.mapCard.querySelectorAll('section').length,1,'reinitialization is harmless');
const persisted=harness(JSON.stringify({cells:'stale',nodes:'local',search:'a'.repeat(200),rings:true,trip:true}));assert.equal(persisted.get('coverageCellFilter').value,'stale');assert.equal(persisted.get('mapNodeScope').value,'local');assert.equal(persisted.get('mapNodeSearch').value.length,120);assert.equal(persisted.get('showSurveyRoute').checked,true);
const invalid=harness(JSON.stringify({cells:'invented',nodes:'invented',search:{bad:true},rings:'yes',trip:'yes'}));assert.equal(invalid.get('coverageCellFilter').value,'observed');assert.equal(invalid.get('mapNodeScope').value,'all');assert.equal(invalid.get('mapNodeSearch').value,'');assert.equal(invalid.get('showSurveyRoute').checked,false);
console.log('PASS: cohesive map filters, existing area/fit handlers, safe preferences, debounced search, reset, trip links, hidden legacy controls, and idempotent initialization.');
