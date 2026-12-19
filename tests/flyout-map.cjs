const fs = require('fs'), vm = require('vm'), assert = require('node:assert/strict');
const flyout = fs.readFileSync('source/dashboard/static/node-flyout.js', 'utf8');
const adapter = fs.readFileSync('source/dashboard/static/offline-map.js', 'utf8');
class Element {
    constructor(tag) { this.tagName=tag; this.children=[]; this.style={}; this.dataset={}; this.isConnected=true; this.options=[]; }
    append(...items) { this.children.push(...items); if(this.tagName==='select') for(const item of items) {this.options.push(item);this.value??=item.value;} }
    prepend(...items) { this.children.unshift(...items); }
    after() {}
    setAttribute(k,v) { this[k]=v; }
    addEventListener() {}
    querySelector(tag) { return this.children.find(child=>child.tagName===tag)||null; }
    replaceChildren(...items) { this.children=[]; this.append(...items); }
}
async function run(saved, includeAdapter=true, closeBeforeFrame=false) {
    let tiles=0, maps=0, positions=0, packs=0;
    const frames=[],calls=[];
    const layer=kind=>({options:{},addTo(){if(kind==='tiles')tiles++;if(kind==='position')positions++;return this;},bindTooltip(){return this;},getBounds(){return [];}});
    const map={setView(){return this;},removeLayer(){},fitBounds(){},invalidateSize(){},remove(){}};
    const context={document:{createElement:tag=>new Element(tag),getElementById:()=>new Element('div')},localStorage:{getItem:()=>saved,setItem(){}},
        L:{map(){maps++;return map;},tileLayer:()=>layer('tiles'),circle:()=>layer('radius'),circleMarker:()=>layer('position'),geoJSON:()=>layer('local'),
            control:()=>({addTo(){this.onAdd();return this;}}),DomUtil:{create:tag=>new Element(tag)},DomEvent:{disableClickPropagation(){},disableScrollPropagation(){}}},
        requestAnimationFrame:fn=>frames.push(fn),clearTimeout,setTimeout,AbortSignal,console,
        fetch:async url=>{calls.push(url);if(url==='/api/explorer/map-pack'){packs++;return {ok:true,json:async()=>({geometry:{type:'FeatureCollection',features:[]},attribution:'Test geography'})};}
            assert.equal(url,'/api/node-control/session');return {ok:true,json:async()=>({unlocked:false})};}};
    context.window=context;vm.createContext(context);
    if(includeAdapter)vm.runInContext(adapter,context);
    vm.runInContext(flyout,context);
    context.enhanceNodeFlyout({node:{node_id:'!12345678',latitude:40,longitude:-100,long_name:'Example'},details:{}});
    if(closeBeforeFrame)context.stopFlyoutRequests();
    frames.forEach(fn=>fn());await new Promise(resolve=>setImmediate(resolve));
    return {tiles,maps,positions,packs,calls};
}
(async()=>{
    const offline=await run('offline');
    assert.equal(offline.tiles,0,'Offline flyout must never attach online tiles');
    assert.equal(offline.packs,1);assert.equal(offline.positions,1);
    const online=await run('online');
    assert.equal(online.tiles,1);assert.equal(online.packs,0);assert.equal(online.positions,1);
    const missing=await run('offline',false);
    assert.equal(missing.tiles,0,'Missing adapter cannot bypass the saved offline choice');
    assert.equal(missing.positions,1);
    const closed=await run('offline',true,true);
    assert.equal(closed.maps,0);assert.equal(closed.tiles,0);assert.equal(closed.packs,0);
    console.log('PASS: flyout honors saved basemap; offline/missing adapter never attaches online tiles; closing cancels deferred map setup.');
})().catch(error=>{console.error(error);process.exitCode=1;});
