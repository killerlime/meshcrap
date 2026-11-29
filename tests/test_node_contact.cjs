'use strict';
// Offline DOM/fetch tests only. No browser, network, radio, or real contact URLs.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('node:assert/strict');
const sourcePath = process.argv[2] || path.join(__dirname, '../source/dashboard/static/node-contact.js');
const source = fs.readFileSync(sourcePath, 'utf8');
const syntheticUrl = 'https://meshtastic.org/v/#SYNTHETIC_CONTACT_ONLY';
const otherUrl = 'https://meshtastic.org/v/#OTHER_SYNTHETIC_CONTACT';
const storageKey = 'receiver-contact-import-request';
const secondaryEndpoint = '/api/secondary-control/action';
const secondaryLabel = 'Secondary radio';
const secondaryStorage = 'secondary-contact-import-request';

class Element {
  constructor(tag = 'div') {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.listeners = new Map();
    this.hidden = false;
    this.disabled = false;
    this.value = '';
    this.style = {};
    this._text = '';
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text; }
  set innerHTML(_) { throw new Error('Unsafe innerHTML assignment'); }
  get innerHTML() { throw new Error('Unexpected innerHTML access'); }
  append(...values) { this.children.push(...values); }
  replaceChildren(...values) { this.children = [...values]; }
  addEventListener(name, handler) { this.listeners.set(name, handler); }
  fire(name) {
    const event = {prevented: false, preventDefault() { this.prevented = true; }};
    const handler = this.listeners.get(name);
    return handler ? handler(event) : undefined;
  }
}

function fixture(overrides = {}) {
  return {
    node_id: '!1234abcd', long_name: 'Garden Relay', short_name: 'GRDN',
    receiver_id: '!01020304', revision: 'current-preview-revision',
    hardware: 'TBEAM', role: 'CLIENT', has_public_key: true,
    public_key_fingerprint: '0123 4567 89ab cdef', allowed: true,
    duplicate: false, ...overrides
  };
}

function harness(initialStorage = {}, config = {}) {
  const ids = [
    'contactImportCard', 'contactImportForm', 'contactImportUrl', 'contactPreview', 'contactDetails',
    'contactNotes', 'contactImportStatus', 'contactApplyButton', 'contactStatusButton',
    'contactPreviewButton', 'contactCancelButton'
  ];
  const elements = Object.fromEntries(ids.map(id => [id, new Element()]));
  elements.contactPreview.hidden = true;
  elements.contactImportCard.dataset = {...config};
  const saved = new Map(Object.entries(initialStorage));
  const writes = [], calls = [], queued = [], created = [];
  const state = {randomCalls: 0, refreshCalls: 0};
  const document = {
    getElementById: id => elements[id] || null,
    createElement: tag => { const element = new Element(tag); created.push(element); return element; }
  };
  const window = {refreshNodeControl: async () => { state.refreshCalls++; }};
  const context = {
    document, window,
    sessionStorage: {
      getItem: key => saved.get(key) || null,
      setItem: (key, value) => { saved.set(key, String(value)); writes.push([key, String(value)]); }
    },
    crypto: {getRandomValues: bytes => {
      const offset = ++state.randomCalls;
      for (let i = 0; i < bytes.length; i++) bytes[i] = (i + offset) & 255;
      return bytes;
    }},
    Uint8Array,
    AbortSignal: {timeout: ms => ({timeoutMs: ms})},
    fetch: async (target, options) => {
      const body = JSON.parse(options.body);
      calls.push({target, method: options.method, headers: {...options.headers}, cache: options.cache, signal: options.signal, body});
      assert.equal(target, config.actionUrl || '/api/node-control/action', 'Only the configured receiver endpoint may be called');
      assert.equal(options.method, 'POST');
      assert.equal(options.headers['Content-Type'], 'application/json');
      assert.equal(options.cache, 'no-store');
      assert.equal(options.signal.timeoutMs, 15000);
      assert.ok(queued.length, 'Every fetch must have an explicit mock response');
      return queued.shift()();
    }
  };
  vm.runInNewContext(source, context, {filename: sourcePath});
  const reply = (data, options = {}) => queued.push(async () => ({
    ok: options.ok !== false,
    json: async () => options.envelope || {ok: options.ok !== false, data}
  }));
  const defer = () => {
    let resolve, reject;
    queued.push(() => new Promise((yes, no) => { resolve = yes; reject = no; }));
    return {
      resolve: data => resolve({ok: true, json: async () => ({ok: true, data})}),
      reject: error => reject(error)
    };
  };
  const edit = value => { elements.contactImportUrl.value = value; return elements.contactImportUrl.fire('input'); };
  return {elements, saved, writes, calls, queued, created, state, reply, defer, edit};
}

async function preview(h, details = fixture(), value = syntheticUrl) {
  h.edit(value); h.reply(details);
  await h.elements.contactImportForm.fire('submit');
}

const tests = [];
const test = (name, run) => tests.push({name, run});

test('Preview validates only and never submits or persists the link', async () => {
  const h = harness();
  assert.equal(h.calls.length, 0);
  assert.equal(h.elements.contactApplyButton.disabled, true);
  await preview(h);
  assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview']);
  assert.deepEqual(h.calls[0].body, {action: 'contact_preview', url: syntheticUrl});
  assert.equal(h.elements.contactApplyButton.disabled, false);
  assert.equal(h.elements.contactPreview.hidden, false);
  assert.equal(h.writes.length, 0);
  assert.equal(h.state.randomCalls, 0);
  assert.equal(h.state.refreshCalls, 0);
});

test('Secondary preview, explicit apply and status stay on the selected endpoint and storage key', async () => {
  const h = harness({[storageKey]: 'primary-request-12345'}, {
    actionUrl: secondaryEndpoint, receiverLabel: secondaryLabel, storageKey: secondaryStorage
  });
  assert.equal(h.calls.length, 0, 'Loading the page must not import or check a contact');
  assert.equal(h.elements.contactStatusButton.hidden, true, 'Primary receiver request cannot appear here');
  await preview(h, fixture({receiver_id:'!05060708'}));
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].target, secondaryEndpoint);
  assert.equal(h.elements.contactApplyButton.textContent, 'Add to ' + secondaryLabel);
  assert.equal(h.elements.contactDetails.children[5].textContent, secondaryLabel + ' · !05060708');
  assert.equal(h.writes.length, 0);
  h.reply({status:'submitted', message:'Contact submitted.'});
  await h.elements.contactApplyButton.fire('click');
  const id = h.calls[1].body.request_id;
  assert.equal(h.calls[1].body.receiver_id, '!05060708');
  assert.deepEqual(h.writes, [[secondaryStorage, id]]);
  assert.equal(h.saved.get(storageKey), 'primary-request-12345');
  h.reply({status:'confirmed', message:'Contact is saved.'});
  await h.elements.contactStatusButton.fire('click');
  assert.ok(h.calls.every(call => call.target === secondaryEndpoint));
  assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview','contact_import','contact_status']);
  assert.deepEqual(h.calls[2].body, {action:'contact_status',request_id:id});
  assert.equal(h.state.randomCalls, 1);
  assert.equal(h.state.refreshCalls, 1);
});

test('Secondary saved status remains separate from the primary receiver after page reload', async () => {
  const primary = 'primary-saved-request', secondary = 'secondary-saved-request';
  const h = harness({[storageKey]:primary,[secondaryStorage]:secondary}, {actionUrl:secondaryEndpoint});
  assert.equal(h.calls.length, 0);
  assert.equal(h.writes.length, 0);
  assert.equal(h.elements.contactStatusButton.hidden, false);
  h.reply({status:'submitted',message:'Waiting for normal reconnect.'});
  await h.elements.contactStatusButton.fire('click');
  assert.deepEqual(h.calls.map(call=>call.body), [{action:'contact_status',request_id:secondary}]);
  assert.equal(h.calls[0].target, secondaryEndpoint);
  assert.equal(h.state.randomCalls, 0);
});

test('Invalid endpoints and cross-receiver storage keys disable all contact actions', async () => {
  const invalid = [
    {actionUrl:'https://evil.example/api/node-control/action'},
    {actionUrl:'//evil.example/api/node-control/action'},
    {actionUrl:'/api/node-control/action?receiver=other'},
    {actionUrl:'/api/node-control/action/'},
    {actionUrl:'/api/unknown-control/action'},
    {actionUrl:'toString'},
    {actionUrl:secondaryEndpoint,storageKey},
    {actionUrl:'/api/node-control/action',storageKey:secondaryStorage}
  ];
  for (const config of invalid) {
    const h = harness({},config);
    assert.equal(h.elements.contactPreviewButton.disabled, true);
    assert.equal(h.elements.contactApplyButton.disabled, true);
    assert.equal(h.elements.contactStatusButton.disabled, true);
    await h.elements.contactImportForm.fire('submit');
    await h.elements.contactApplyButton.fire('click');
    await h.elements.contactStatusButton.fire('click');
    assert.equal(h.calls.length, 0);
    assert.equal(h.writes.length, 0);
    assert.match(h.elements.contactImportStatus.textContent,/invalid receiver configuration/);
  }
});

test('Configured receiver labels are rendered as text', async () => {
  const label = '<img src=x onerror=alert(1)>';
  const h = harness({}, {actionUrl:secondaryEndpoint,receiverLabel:label});
  await preview(h);
  assert.equal(h.elements.contactApplyButton.textContent, 'Add to '+label);
  assert.equal(h.elements.contactDetails.children[5].textContent,label+' · !01020304');
});

test('Names, reasons and fingerprints are rendered as literal text', async () => {
  const h = harness();
  const name = '<img src=x onerror=alert(1)>';
  const short = '<svg>';
  const reason = '<script>evil()</script>';
  await preview(h, fixture({long_name: name, short_name: short, reason}));
  const cells = h.elements.contactDetails.children;
  assert.equal(cells[1].textContent, `${name} (${short})`);
  assert.equal(h.elements.contactNotes.textContent, reason);
  assert.ok(h.created.every(element => ['DT', 'DD'].includes(element.tagName)));
  assert.ok(h.created.every(element => element.children.length === 0));
});

test('Apply requires a valid current preview, including programmatic click attempts', async () => {
  const h = harness();
  await h.elements.contactApplyButton.fire('click');
  assert.equal(h.calls.length, 0);
  h.edit(syntheticUrl);
  h.reply(null, {ok: false, envelope: {ok: false, error: 'Malformed contact link'}});
  await h.elements.contactImportForm.fire('submit');
  await h.elements.contactApplyButton.fire('click');
  assert.equal(h.elements.contactApplyButton.disabled, true);
  assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview']);
  assert.match(h.elements.contactImportStatus.textContent, /Malformed contact link/);
});

test('Duplicate and blocked previews cannot be applied', async () => {
  for (const details of [fixture({duplicate: true}), fixture({allowed: false, reason: 'Known public key differs'})]) {
    const h = harness();
    await preview(h, details);
    assert.equal(h.elements.contactApplyButton.disabled, true);
    await h.elements.contactApplyButton.fire('click');
    assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview']);
    assert.equal(h.writes.length, 0);
    assert.equal(h.state.randomCalls, 0);
  }
});

test('An already confirmed import exposes saved-status checking without resubmission', async () => {
  const h = harness();
  const id = 'confirmed-request-id-123456';
  await preview(h, fixture({allowed: false, duplicate: true, confirmed_request_id: id}));
  assert.equal(h.elements.contactApplyButton.disabled, true);
  assert.equal(h.elements.contactStatusButton.hidden, false);
  assert.deepEqual(h.writes, [[storageKey, id]]);
  assert.equal(h.saved.get(storageKey), id);
  h.reply({status: 'confirmed', message: 'Contact is saved'});
  await h.elements.contactStatusButton.fire('click');
  assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview', 'contact_status']);
  assert.deepEqual(h.calls[1].body, {action: 'contact_status', request_id: id});
  assert.equal(h.state.randomCalls, 0);
  assert.equal(h.state.refreshCalls, 1);
});

test('Editing a link invalidates an existing preview and protects programmatic changes', async () => {
  const h = harness();await preview(h);
  h.edit(otherUrl);
  assert.equal(h.elements.contactPreview.hidden, true);
  assert.equal(h.elements.contactApplyButton.disabled, true);
  await h.elements.contactApplyButton.fire('click');
  assert.equal(h.calls.length, 1);
  await preview(h);
  // Also cover a changed value that did not dispatch an input event.
  h.elements.contactImportUrl.value = otherUrl;
  await h.elements.contactApplyButton.fire('click');
  assert.equal(h.calls.length, 2);
  assert.equal(h.elements.contactApplyButton.disabled, true);
  assert.match(h.elements.contactImportStatus.textContent, /link changed/i);
});

test('A stale asynchronous preview cannot enable a different current URL', async () => {
  const h = harness();h.edit(syntheticUrl);const pending = h.defer();
  const request = h.elements.contactImportForm.fire('submit');
  assert.equal(h.elements.contactPreviewButton.disabled, true);
  h.edit(otherUrl);
  pending.resolve(fixture());await request;
  assert.equal(h.elements.contactPreview.hidden, true);
  assert.equal(h.elements.contactApplyButton.disabled, true);
  await h.elements.contactApplyButton.fire('click');
  assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview']);
  assert.match(h.elements.contactImportStatus.textContent, /link changed/i);
});

test('An asynchronous preview may finish when the original exact URL is restored', async () => {
  const h = harness();h.edit(syntheticUrl);const pending = h.defer();
  const request = h.elements.contactImportForm.fire('submit');
  h.edit(otherUrl);h.edit(syntheticUrl);
  pending.resolve(fixture());await request;
  assert.equal(h.elements.contactApplyButton.disabled, false);
  assert.equal(h.elements.contactPreview.hidden, false);
  assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview']);
});

test('Explicit apply submits the reviewed URL, receiver, revision and one request ID exactly once', async () => {
  const h = harness();await preview(h);
  const pending = h.defer();
  const request = h.elements.contactApplyButton.fire('click');
  await h.elements.contactApplyButton.fire('click');
  await h.elements.contactImportForm.fire('submit');
  assert.equal(h.state.randomCalls, 1);
  assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview', 'contact_import']);
  const body = h.calls[1].body;
  assert.deepEqual(Object.keys(body).sort(), ['action', 'url', 'receiver_id', 'revision', 'request_id'].sort());
  assert.equal(body.url, syntheticUrl);
  assert.equal(body.receiver_id, '!01020304');
  assert.equal(body.revision, 'current-preview-revision');
  assert.match(body.request_id, /^[0-9a-f]{32}$/);
  assert.deepEqual([...h.saved.entries()], [[storageKey, body.request_id]]);
  assert.deepEqual(h.writes, [[storageKey, body.request_id]]);
  assert.ok(!JSON.stringify(h.writes).includes(syntheticUrl));
  pending.resolve({status: 'submitted', message: 'Contact submitted; verification pending.'});await request;
  assert.equal(h.elements.contactImportUrl.value, '');
  assert.equal(h.elements.contactApplyButton.disabled, true);
  assert.equal(h.elements.contactStatusButton.hidden, false);
  assert.equal(h.state.refreshCalls, 0);
  await h.elements.contactApplyButton.fire('click');
  assert.equal(h.calls.length, 2);
});

test('An uncertain import POST never retries and preserves only its request ID', async () => {
  const h = harness();await preview(h);
  const pending = h.defer();
  const request = h.elements.contactApplyButton.fire('click');
  pending.reject(new Error('Connection interrupted'));await request;
  await new Promise(resolve => setImmediate(resolve));
  await h.elements.contactApplyButton.fire('click');
  assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview', 'contact_import']);
  assert.equal(h.elements.contactImportUrl.value, '');
  assert.equal(h.elements.contactPreview.hidden, true);
  assert.equal(h.elements.contactApplyButton.disabled, true);
  assert.equal(h.state.randomCalls, 1);
  assert.equal(h.saved.size, 1);
  assert.equal(h.saved.get(storageKey), h.calls[1].body.request_id);
  assert.match(h.elements.contactImportStatus.textContent, /not retried.*Check saved contact/);
});

test('Check saved contact requests saved status only and never imports or requests radio readback', async () => {
  const requestId = 'a'.repeat(32);
  const h = harness({[storageKey]: requestId});
  assert.equal(h.elements.contactStatusButton.hidden, false);
  h.reply({status: 'submitted', message: 'Still awaiting a normal reconnect.'});
  await h.elements.contactStatusButton.fire('click');
  assert.deepEqual(h.calls.map(call => call.body), [{action: 'contact_status', request_id: requestId}]);
  assert.equal(h.writes.length, 0);
  assert.equal(h.state.randomCalls, 0);
  assert.equal(h.state.refreshCalls, 0);
  h.reply({status: 'confirmed', message: 'Contact confirmed from normal reconnect.'});
  await h.elements.contactStatusButton.fire('click');
  assert.ok(h.calls.every(call => call.body.action === 'contact_status'));
  assert.ok(h.calls.every(call => !('url' in call.body) && !('readback' in call.body) && !('operation' in call.body)));
  assert.equal(h.state.refreshCalls, 1, 'Confirmed status may refresh the existing cached node-control view');
});

test('Without a saved request, Check saved contact cannot issue any request', async () => {
  const h = harness();
  assert.equal(h.elements.contactStatusButton.hidden, true);
  await h.elements.contactStatusButton.fire('click');
  assert.equal(h.calls.length, 0);
});

test('Cancellation discards the preview without submitting', async () => {
  const h = harness();await preview(h);
  await h.elements.contactCancelButton.fire('click');
  await h.elements.contactApplyButton.fire('click');
  assert.equal(h.elements.contactPreview.hidden, true);
  assert.equal(h.elements.contactApplyButton.disabled, true);
  assert.equal(h.writes.length, 0);
  assert.deepEqual(h.calls.map(call => call.body.action), ['contact_preview']);
});

test('A page without the contact form exits without side effects', () => {
  let sideEffects = 0;
  vm.runInNewContext(source, {
    document: {getElementById: () => null},
    fetch: () => { sideEffects++; },
    sessionStorage: {getItem: () => { sideEffects++; }}
  }, {filename: sourcePath});
  assert.equal(sideEffects, 0);
});

(async () => {
  for (const {name, run} of tests) {
    await run();
    console.log('PASS: ' + name);
  }
  console.log(`PASS: ${tests.length} contact-import UI behavioral tests; mocked requests only.`);
})().catch(error => { console.error(error);process.exitCode = 1; });
