const fs = require('fs'), vm = require('vm'), assert = require('node:assert/strict');
const html = fs.readFileSync(process.env.DASHBOARD_TEMPLATE || 'source/dashboard/templates/index.html', 'utf8');
const between = (start, end) => html.slice(html.indexOf(start), html.indexOf(end, html.indexOf(start)));
const historySource = between('let nodeHistoryGeneration =', '\nfunction renderDetail(');
const drawerSource = between('let telemetryGeneration =', '\nasync function saveNodeNote(')
    + between('function closeTelemetry(', '\nfunction renderTelemetry(');
const settle = () => new Promise(resolve => setImmediate(resolve));
class Element {
    constructor() { this.open = false; this.hidden = false; this.isConnected = true; this.dataset = {}; this.attributes = {}; this.textContent = ''; this.classList = {add(){}, remove(){}}; }
    setAttribute(name, value) { this.attributes[name] = value; }
    replaceChildren() { this.cleared = true; }
    closest() { return this; }
    querySelector() { return this; }
    focus(options) { this.focused = options; }
    showModal() { this.open = true; this.modal = true; }
    close() { this.open = false; }
    scrollIntoView(options) { this.scrolled = options; }
}
function harness(source) {
    const elements = new Map(), pending = [], rendered = [], opener = new Element();
    const document = {activeElement:opener, body:{style:{overflow:'auto'}}, getElementById(id) { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); }};
    const context = {document, window:{stopFlyoutRequests(){rendered.push('stop');}}, hours:24, selectedNode:null, batteryTrendChart:null, AbortController, setTimeout, clearTimeout, matchMedia:()=>({matches:true}),
        fetch(url, options) { return new Promise((resolve, reject) => pending.push({url, options, resolve, reject})); },
        renderDetail:d=>rendered.push(['detail',d]), renderCharts:d=>rendered.push(['history',d]), renderTelemetry:d=>rendered.push(['telemetry',d])};
    vm.createContext(context); vm.runInContext(source, context);
    const response = (request, value, ok = true) => request.resolve({ok,json:async()=>value});
    return {context,document,elements,pending,rendered,opener,response};
}
(async () => {
    // A delayed first node must never replace the newly selected node.
    const h = harness(historySource);
    const first = h.context.selectNode('!11111111');
    const second = h.context.selectNode('!22222222');
    assert.equal(h.pending[0].options.signal.aborted, true);
    h.response(h.pending[2], {id:'second'}); h.response(h.pending[3], ['second']); await second;
    h.response(h.pending[0], {id:'first'}); h.response(h.pending[1], ['first']); await first;
    assert.deepEqual(h.rendered, [['detail',{id:'second'}],['history',['second']]]);
    assert.equal(h.document.getElementById('detailcard').attributes['aria-busy'], 'false');
    // Time-window changes also invalidate an otherwise successful response.
    const third = h.context.selectNode('!33333333'); h.context.hours = 48;
    h.response(h.pending[4], {id:'wrong window'}); h.response(h.pending[5], []); await third;
    assert.equal(h.rendered.length, 2);
    // A partial HTTP failure may not render mismatched detail/history.
    const failed = h.context.selectNode('!44444444');
    h.response(h.pending[6], {}, false); h.response(h.pending[7], []); await failed;
    assert.equal(h.rendered.length, 2);
    assert.match(h.document.getElementById('nodeHistoryStatus').textContent, /Could not load/);
    assert.equal(h.document.getElementById('snrchart').hidden, true);

    const d = harness(drawerSource);
    const opened = d.context.openTelemetry('!11111111');
    const drawer = d.document.getElementById('telemetryDrawer');
    assert.equal(drawer.modal, true); assert.equal(drawer.open, true); assert.ok(drawer.focused);
    assert.equal(d.document.body.style.overflow, 'hidden');
    let chartDestroyed = 0;
    d.context.batteryTrendChart = {destroy(){chartDestroyed++;}};
    d.context.closeTelemetry();
    assert.equal(chartDestroyed, 1, 'closing the drawer releases its retained chart');
    assert.equal(drawer.open, false); assert.equal(d.document.body.style.overflow, 'auto');
    assert.ok(d.opener.focused); assert.equal(d.pending[0].options.signal.aborted, true);
    d.response(d.pending[0], {id:'closed'}); await opened;
    assert.equal(d.rendered.some(row=>Array.isArray(row)&&row[0]==='telemetry'), false);
    // Internal navigation must activate Nodes and select the actual flyout node.
    const reopened = d.context.openTelemetry('!55555555');
    d.response(d.pending[1], {id:'current'}); await reopened;
    const order = [];
    d.document.getElementById('dashboard-tab-nodes').click = () => order.push('nodes');
    d.context.selectNode = id => order.push(id);
    d.context.viewTelemetryHistory();
    assert.deepEqual(order, ['nodes','!55555555']);
    assert.ok(d.document.getElementById('detailcard').focused);
    assert.equal(d.document.getElementById('detailcard').scrolled.behavior, 'instant');
    assert.equal(drawer.open, false);
    await settle();
    console.log('PASS: latest node/window owns RF details; failed/closed reads cannot render; modal cleanup restores focus; RF History opens the selected node.');
})().catch(error => { console.error(error); process.exitCode = 1; });
