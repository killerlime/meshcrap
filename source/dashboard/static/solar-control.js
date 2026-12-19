(function (root) {
  'use strict';
  const safeName = name => typeof name === 'string' && /^[a-z][a-z0-9_]{0,79}$/.test(name) && !['constructor', 'prototype'].includes(name);
  const nodeId = value => {
    const text = String(value).trim();
    if (!/^![0-9a-f]{8}$/i.test(text) || ['!00000000', '!ffffffff'].includes(text.toLowerCase())) throw new Error('Enter a node ID such as !01234567.');
    return text.toLowerCase();
  };
  function readValue(field, input) {
    const scalar = text => {
      if (field.type === 'number') {
        if (field.name === 'ignore_incoming' && /^![0-9a-f]{8}$/i.test(text)) return parseInt(nodeId(text).slice(1), 16);
        if (String(text).trim() === '' || !Number.isFinite(Number(text))) throw new Error('Enter a valid number for ' + field.label + '.');
        const number = Number(text);
        if (Number.isInteger(number) && !Number.isSafeInteger(number)) throw new Error('This number is too large to edit safely.');
        if (field.name === 'ignore_incoming' && (!Number.isInteger(number) || number <= 0 || number >= 0xffffffff)) throw new Error('Blocklist entries must be valid node IDs or unsigned node numbers.');
        return number;
      }
      if (field.type === 'boolean') {
        if (typeof text === 'boolean') return text;
        if (!['true', 'false'].includes(text)) throw new Error('Use true or false for ' + field.label + '.');
        return text === 'true';
      }
      if (field.type === 'enum' && !(field.options || []).includes(text)) throw new Error('Choose a valid value for ' + field.label + '.');
      return text;
    };
    return field.repeated ? input.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean).map(scalar) : scalar(field.type === 'boolean' ? input.checked : input.value);
  }
  function collectChanges(readers) {
    const changes = {};
    for (const reader of readers) {
      const value = readValue(reader.field, reader.input);
      if (JSON.stringify(value) === reader.initial) continue;
      if (!reader.path.every(safeName)) throw new Error('Unsupported setting name.');
      let at = changes;
      for (const name of reader.path.slice(0, -1)) at = at[name] || (at[name] = {});
      at[reader.path[reader.path.length - 1]] = value;
    }
    return changes;
  }
  function sendBlock(state, wait) {
    if (!state || state.configured === false) return 'No remote radio is configured.';
    if (state.selected === false) return 'Use this radio to pin its cached key before requesting data.';
    if (!state.controls_enabled) return 'Radio controls are disabled in local configuration.';
    if (!state.connected) return 'The configured sending radio is unavailable.';
    if (state.global_pending || state.pending) return state.jobs?.some(job => job.pending) ? 'Waiting for the current remote request.' : 'Waiting for another radio’s request on the shared sending radio.';
    if (wait > 0) return 'Next radio request in ' + wait + 's.';
    return '';
  }
  const statusNames = {waiting:'Awaiting reply', acknowledged:'Acknowledged — not verified', response:'Reply received', submitted:'Sent — not verified', verified:'Verified by explicit readback', mismatch:'Readback differs from requested settings', timeout:'Timed out — not confirmed', uncertain:'Send outcome unknown', rejected:'Rejected'};
  if (typeof module === 'object' && module.exports) module.exports = {nodeId, readValue, collectChanges, sendBlock, statusNames};
  if (!root.document) return;

  const $ = id => document.getElementById(id);
  const el = (tag, text = '') => {const item = document.createElement(tag); item.textContent = text; return item;};
  const text = (id, value) => {$(id).textContent = value;};
  const stamp = value => {const d = new Date(typeof value === 'number' ? value * 1000 : value); return Number.isNaN(d.getTime()) ? 'Unknown time' : d.toLocaleString(undefined, {timeZoneName:'short'});};
  const uuid = () => {const bytes = new Uint8Array(16); crypto.getRandomValues(bytes); return Array.from(bytes, x => x.toString(16).padStart(2, '0')).join('');};
  let state = null, authorized = false, busy = false, dirty = false, readers = [], rendered = '', renderedSection = '', renderedEditable = false, pending = null;
  let renderedCatalog = '', renderedJobs = '';
  let targets = [], selectedTarget = '', targetsLoading = null, selectionPending = false;
  let loading = null, generation = 0, nextAllowed = 0, lastPoll = 0, editorSerial = 0;
  const wait = () => Math.max(0, Math.ceil((nextAllowed - Date.now()) / 1000));
  const report = () => state?.reports?.[$('section').value];
  const say = message => text('status', message);
  const candidate = () => targets.find(item => item.target_id === selectedTarget);
  const selectionCurrent = (id, version) => authorized && id === selectedTarget && version === generation;
  const identity = (label, id) => [label, id].filter(Boolean).join(' · ');
  function lock() {
    authorized = false; generation++; selectedTarget = ''; targets = []; state = null; renderedCatalog = ''; renderedJobs = ''; readers = []; rendered = ''; renderedSection = ''; pending = null; dirty = false;
    $('controls').hidden = true; $('unlock').hidden = false; $('fields').replaceChildren(); $('jobs').replaceChildren();
    $('confirm').close(); $('review').textContent = ''; $('key').value = ''; $('targetPicker').replaceChildren(); updateButtons();
  }
  async function request(url, body) {
    const response = await fetch(url, {method:body ? 'POST' : 'GET', headers:body ? {'Content-Type':'application/json'} : {}, body:body ? JSON.stringify(body) : undefined, cache:'no-store', signal:AbortSignal.timeout(15000)});
    let result;
    try {result = await response.json();} catch {throw new Error('The collector returned an unreadable response. No change confirmed.');}
    if (response.status === 401) lock();
    if (!response.ok || result.ok === false) throw new Error(result.error || 'Request failed. No change confirmed.');
    return result.data || result;
  }
  const action = body => request('/api/solar-control/action', body);
  function visible() {
    if (document.hidden) return false;
    try {
      for (let item = root.frameElement; item; item = item.parentElement) {
        const style = item.ownerDocument.defaultView.getComputedStyle(item);
        if (item.hidden || style.display === 'none' || style.visibility === 'hidden') return false;
      }
    } catch {return false;}
    return true;
  }
  function updateButtons() {
    const blocked = busy || !authorized || selectionPending || candidate()?.eligible === false || candidate()?.key_status === 'changed' || !!sendBlock(state, wait());
    const current = report(), spec = state?.catalog?.find(item => item.id === $('section').value);
    $('read').disabled = blocked || spec?.readable === false || !spec || (!state?.metadata_ready && spec.id !== 'metadata');
    $('preview').disabled = busy || !authorized || candidate()?.eligible === false || !readers.length || !current?.can_edit || current.revision !== rendered || !!current.stale || !state?.session_ready;
    $('reviewOperation').disabled = blocked || !state?.metadata_ready || !state?.session_ready;
    if($('remoteContactPreview'))$('remoteContactPreview').disabled=blocked||!state?.metadata_ready||!state?.session_ready;
    $('refresh').disabled = busy || !!loading || selectionPending || !selectedTarget; $('download').disabled = busy || !authorized || !state || state.target_id !== selectedTarget;
    $('targetPicker').disabled = busy || !targets.length; $('refreshTargets').disabled = busy || !!targetsLoading || !authorized;
    $('activateTarget').hidden = state?.selected !== false;
    $('activateTarget').disabled = busy || !authorized || selectionPending || !candidate() || candidate().key_status === 'changed' || state?.selected !== false;
    $('section').disabled = busy || !state?.catalog?.length;
    $('useLatest').disabled = busy;
    const expired = pending?.expires_at && Date.now() >= pending.expires_at * 1000;
    $('apply').disabled = blocked || !pending || pending.target_id !== selectedTarget || !!expired;
    text('cooldown', (candidate()?.key_status === 'changed' ? 'Cached key changed. Verify this radio before sending.' : sendBlock(state, wait())) || 'Ready · one request at a time');
    if (pending?.expires_at) text('reviewExpiry', expired ? 'This review expired. Cancel and prepare it again.' : 'Review expires at ' + stamp(pending.expires_at) + '.');
  }
  function buildFields(fields, container, path = [], editable = true, depth = 0) {
    if (depth > 8) return;
    const grid = el('div'); grid.className = 'grid'; container.append(grid);
    for (const field of (fields || []).slice(0, 200)) {
      if (!safeName(field.name)) continue;
      const full = [...path, field.name];
      if (field.secret || field.type === 'bytes') {
        const box = el('div'); box.className = 'field'; box.append(el('span', field.label || field.name), el('output', 'Hidden · read-only')); grid.append(box); continue;
      }
      if (field.type === 'message') {
        const box = el('fieldset'); box.append(el('legend', field.label || field.name)); container.append(box);
        if (field.repeated) {
          box.append(el('p', 'Repeated entries are read-only.'));
          for (const fields of (field.items || []).slice(0, 100)) buildFields(fields, box, full, false, depth + 1);
        } else buildFields(field.fields, box, full, editable && field.editable !== false, depth + 1);
        continue;
      }
      const allowed = editable && field.editable === true && ['string','number','boolean','enum'].includes(field.type);
      let host = grid;
      if (field.name === 'ignore_incoming') {
        host = el('fieldset'); host.append(el('legend', 'LoRa sender blocklist'), el('p', 'Drop packets from these sender IDs. This is separate from ignored node-list entries. Trusted admin radios are protected.'));
        container.append(host);
      }
      const label = el(allowed ? 'label' : 'div', field.label || field.name); label.className = 'field'; host.append(label);
      if (!allowed) {label.append(el('output', field.value == null ? 'Not reported' : typeof field.value === 'object' ? JSON.stringify(field.value) : String(field.value)), el('small', 'Read-only')); continue;}
      const input = el(field.repeated ? 'textarea' : field.type === 'enum' ? 'select' : 'input');
      input.id = 'remote-field-' + (++editorSerial); label.htmlFor = input.id;
      if (field.repeated) {
        input.rows = 3;
        input.value = (field.value || []).map(value => field.name === 'ignore_incoming' ? '!' + Number(value).toString(16).padStart(8, '0') : String(value)).join('\n');
        label.append(el('small', field.name === 'ignore_incoming' ? 'One node ID (!01234567) or decimal node number per line.' : 'One value per line.'));
      } else if (field.type === 'enum') {
        for (const value of field.options || []) {const option = el('option', value); option.value = value; input.append(option);} input.value = field.value;
      } else if (field.type === 'boolean') {input.type = 'checkbox'; input.checked = !!field.value;}
      else {input.type = field.type === 'number' ? 'number' : 'text'; input.value = field.value ?? ''; input.autocomplete = 'off'; if (field.type === 'number') input.step = 'any';}
      label.append(input);
      try {readers.push({field, input, path:full, initial:JSON.stringify(readValue(field, input))});} catch {input.disabled = true; label.append(el('small', 'Unsupported saved value — request this section again.'));}
    }
  }
  function renderEditor(force = false) {
    const current = report(), section = $('section').value;
    const editable = !!current?.can_edit;
    const changed = section !== renderedSection || (current?.revision || '') !== rendered || editable !== renderedEditable;
    if ((dirty || $('confirm').open) && !force) {$('newer').hidden = !changed; updateButtons(); return;}
    $('newer').hidden = true;
    text('reportStamp', current ? 'Saved reply: ' + stamp(current.observed_at) + (current.stale ? ' · stale — request again before editing' : '') : 'No saved response for this section.');
    if (!changed && !force) {updateButtons(); return;}
    renderedSection = section; rendered = current?.revision || ''; renderedEditable = editable; readers = []; dirty = false; $('fields').replaceChildren();
    if (current) buildFields(current.fields, $('fields'), [], current.can_edit !== false);
    else $('fields').append(el('p', 'Use Request from radio to collect this section.'));
    updateButtons();
  }
  function renderJobs() {
    const signature = JSON.stringify((state.jobs || []).slice(0, 40));
    if (signature === renderedJobs) return;
    renderedJobs = signature;
    const open = new Set(Array.from($('jobs').querySelectorAll('details[open]'), item => item.dataset.id));
    $('jobs').replaceChildren();
    for (const job of (state.jobs || []).slice(0, 40)) {
      const box = el('details'); box.dataset.id = job.request_id; box.open = open.has(job.request_id);
      box.append(el('summary', [job.operation || job.section || job.action, statusNames[job.status] || job.status, stamp(job.requested_at)].filter(Boolean).join(' · ')));
      const outcome = {response:'A validated reply was received from the configured remote radio.', verified:'An explicit readback matched the requested settings.', mismatch:'The remote settings differ from the requested values. Review the saved reply.', timeout:'No confirmed reply arrived before the timeout. No automatic retry was sent.', rejected:'The radio rejected this request; no successful change is confirmed.'}[job.status];
      if (outcome || job.message) box.append(el('p', outcome || job.message));
      box.append(el('small', 'Request ' + job.request_id));
      if (job.action === 'solar_apply' && job.section) {
        const button = el('button', 'Select section for readback'); button.type = 'button';
        button.onclick = () => {if (dirty && !root.confirm('Discard these unsaved edits and select the readback section?')) return; $('section').value = job.section; renderEditor(true); sectionNote(); $('read').focus();};
        const line = el('p'); line.append(button); box.append(line);
      }
      $('jobs').append(box);
    }
    if (!state.jobs?.length) $('jobs').append(el('p', 'No remote requests recorded.'));
  }
  function sectionNote() {
    const spec = state?.catalog?.find(item => item.id === $('section').value);
    text('sectionNote', !state?.metadata_ready ? 'Request metadata first to identify the remote radio. Some sections may not be supported by its firmware.' : (spec?.editable ? 'Request this section before editing. Only permitted fields can be changed.' : 'This section is read-only.') + (!state?.session_ready ? ' Request a section to renew remote authorization before changing settings.' : ''));
  }
  function renderState() {
    $('controls').hidden = false; $('unlock').hidden = true;
    text('target', identity(state.target_label, state.target_id)); text('receiver', identity(state.receiver_label, state.receiver_id));
    text('connection', state.configured === false ? 'Remote administration is not configured.' : state.connected ? 'Verified sending radio connected' : (state.connection_error || 'Sending radio unavailable or identity mismatch'));
    const observed = state.observed || state.target_observed;
    text('observed', observed ? 'Collector observation (not the remote node list): ' + [observed.battery != null ? 'battery ' + observed.battery + '%' : '', observed.voltage != null ? observed.voltage + ' V' : '', observed.last_heard ? 'heard ' + stamp(observed.last_heard) : ''].filter(Boolean).join(' · ') : '');
    const signature = JSON.stringify(state.catalog || []);
    if (signature !== renderedCatalog) {
      renderedCatalog = signature;
      const selected = $('section').value || 'metadata';
      $('section').replaceChildren();
      for (const item of state.catalog || []) {const option = el('option', item.label || item.id); option.value = item.id; $('section').append(option);}
      if ((state.catalog || []).some(item => item.id === selected)) $('section').value = selected;
    }
    sectionNote(); renderEditor(); renderJobs(); updateButtons();
  }
  function describeTarget() {
    const item = candidate();
    const keyLabels = {unregistered:'Cached key · not pinned', pinned:'Pinned cached key', changed:'Key changed · requests blocked', unavailable:'Cached key unavailable'};
    text('targetKey', item ? (keyLabels[item.key_status] || 'Key unavailable') + (item.key_fingerprint ? ' · ' + item.key_fingerprint : '') : 'No radio selected');
    text('targetEligibility', item?.eligible === false ? (item.eligibility_reason || 'Saved history is available; fresh requests are blocked.') : item?.name_matches_prefix === false ? 'Previously registered radio. Its name changed; the pinned key still identifies it.' : 'Selecting a radio remembers its cached key locally without sending radio traffic. Request metadata explicitly to check remote access.');
    const checkedAt = Object.values(state?.reports || {}).filter(item => item.admin_access_confirmed && item.observed_at).map(item => item.observed_at).sort((a, b) => new Date(typeof a === 'number' ? a * 1000 : a) - new Date(typeof b === 'number' ? b * 1000 : b)).pop();
    text('targetAccess', checkedAt ? 'Admin reply received ' + stamp(checkedAt) + '. This is a saved result.' : item?.admin_access === 'previously_confirmed' ? 'Previously confirmed · current access has not been checked.' : 'Access not checked');
  }
  function clearTarget() {
    state = null; loading = null; selectionPending = false; readers = []; rendered = ''; renderedSection = ''; renderedEditable = false; renderedCatalog = ''; renderedJobs = ''; dirty = false; pending = null; nextAllowed = 0;
    $('confirm').close(); text('review', ''); $('fields').replaceChildren(); $('jobs').replaceChildren(); $('section').replaceChildren(); $('newer').hidden = true;
    text('reportStamp', ''); text('observed', ''); text('receiver', '—'); text('connection', 'Loading saved results…');
    text('target', identity(candidate()?.label, selectedTarget)); describeTarget(); updateButtons();
  }
  async function chooseTarget(id, activate = false) {
    if (busy && activate) {$('targetPicker').value = selectedTarget; return;}
    if (id !== selectedTarget && (dirty || pending) && !root.confirm('Discard unsaved edits and close this review to switch radios?')) {$('targetPicker').value = selectedTarget; return;}
    if (!targets.some(item => item.target_id === id)) return;
    selectedTarget = id; generation++; const version = generation; clearTarget(); $('targetPicker').value = id;
    if (activate) {
      const item = candidate();
      if (!item || item.key_status === 'changed') {say('The cached key changed. Verify this radio before using remote administration.'); await loadState(); return;}
      selectionPending = true; updateButtons();
      try {
        const data = await action({action:'solar_select', target_id:id, key_fingerprint:item.key_fingerprint});
        if (!selectionCurrent(id, version)) return;
        if (data.target_id !== id) throw new Error('The collector returned a different target. No action confirmed.');
        if (item.key_status === 'unregistered' && data.selected !== false) item.key_status = 'pinned';
      } catch (error) {if (selectionCurrent(id, version)) say(error.message);}
      finally {if (selectionCurrent(id, version)) {selectionPending = false; describeTarget(); updateButtons();}}
    }
    if (selectionCurrent(id, version)) return await loadState();
    return false;
  }
  async function loadTargets() {
    if (!authorized) return;
    if (targetsLoading) return targetsLoading;
    const version = generation;
    const task = (async () => {
      try {
        const data = await action({action:'solar_targets'});
        if (!authorized || version !== generation) return;
        const allowed = (data.targets || []).filter(item => {try {return nodeId(item.target_id) === item.target_id;} catch {return false;}});
        const exists = allowed.some(item => item.target_id === selectedTarget);
        if (!exists && (dirty || pending)) {say('The selected radio is no longer listed. Your draft is kept until you choose another radio.'); state = null; updateButtons(); return;}
        targets = allowed; $('controls').hidden = false; $('unlock').hidden = true;
        $('targetPicker').replaceChildren();
        for (const item of targets) {const option = el('option', identity(item.label, item.target_id) + (item.key_status === 'changed' ? ' · key changed' : '')); option.value = item.target_id; $('targetPicker').append(option);}
        text('targetNote', data.warning || 'The list follows the collector’s configured scope. A name or cached key does not prove admin access.');
        const id = exists ? selectedTarget : targets[0]?.target_id;
        if (!id) {selectedTarget = ''; generation++; clearTarget(); say('No eligible radios are in the collector’s configured scope. No radio requests were sent.'); return;}
        if (exists) {$('targetPicker').value = id; describeTarget(); updateButtons(); return true;}
        return await chooseTarget(id, false);
      } catch (error) {if (authorized && version === generation) say(error.message); return false;}
    })();
    targetsLoading = task; updateButtons();
    try {return await task;} finally {if (targetsLoading === task) targetsLoading = null; updateButtons();}
  }
  async function loadState() {
    if (!authorized || !selectedTarget) return;
    if (loading) return loading;
    const current = generation, id = selectedTarget;
    const task = (async () => {
      try {
        const data = await action({action:'solar_state', target_id:id});
        if (!selectionCurrent(id, current)) return;
        if (data.target_id !== id) throw new Error('Saved results belong to a different radio. They were not displayed.');
        state = data;
        const item = candidate();
        if (item) {for (const key of ['eligible','key_status','key_fingerprint','name_matches_prefix','admin_access']) if (data[key] !== undefined) item[key] = data[key]; if (data.eligible === false) item.eligibility_reason = data.connection_error;}
        nextAllowed = Date.now() + Math.max(0, Number(data.retry_after) || 0) * 1000; renderContacts(); renderState(); describeTarget(); return true;
      } catch (error) {if (selectionCurrent(id, current)) say(error.message); return false;} finally {if (selectionCurrent(id, current)) lastPoll = Date.now();}
    })();
    loading = task; updateButtons();
    try {return await task;} finally {if (loading === task) loading = null; updateButtons();}
  }
  async function sendOnce(body) {
    if (busy || body.target_id !== selectedTarget) return;
    const blocked = candidate()?.eligible === false ? (candidate().eligibility_reason || 'This radio is not currently eligible for fresh requests.') : candidate()?.key_status === 'changed' ? 'Cached key changed. Verify this radio before sending.' : sendBlock(state, wait()); if (blocked) {say(blocked); return;}
    const id = selectedTarget, version = generation;
    busy = true; updateButtons();
    try {
      const result = await action(body);
      if (!selectionCurrent(id, version)) return;
      if (result.target_id !== id) throw new Error('The collector returned a different target. No action confirmed.');
      say(result.message || statusNames[result.status] || 'Request recorded. Check saved results for its outcome.');
    } catch (error) {if (selectionCurrent(id, version)) say(error.message + ' Do not resend until you have checked saved results.');}
    finally {if (selectionCurrent(id, version)) {if (loading) await loading; await loadState();} busy = false; updateButtons();}
  }
  function openReview(body, title, description, warning, requireId = false) {
    pending = body; text('confirmTitle', title); text('reviewTarget', identity(state.receiver_label, state.receiver_id) + ' → ' + identity(state.target_label, state.target_id));
    text('review', description); text('reviewWarning', warning); $('confirmLabel').hidden = !requireId; $('confirmNode').value = ''; $('confirmNode').setCustomValidity(''); text('reviewExpiry', '');
    $('confirm').showModal(); updateButtons(); $('cancel').focus();
  }
  function operationNote() {
    const operation = $('operation').value, local = operation === 'reboot';
    $('nodeLabel').hidden = local; $('operationNode').required = !local;
    const notes = {ignore:'Ignore this node on the remote radio. Blocking behavior and retained data depend on firmware. A delivery ACK does not confirm the resulting block list.', unignore:'Stop ignoring this node on the remote radio.', favorite:'Mark this node as a favorite on the remote radio.', unfavorite:'Remove the favorite flag on the remote radio.', remove_node:'Remove this entry from the remote radio. Traffic may rediscover it. Dashboard history is retained.', reboot:'Reboot the configured remote radio. Its connection may be interrupted and it may require local recovery.'};
    text('operationNote', notes[operation] || '');
  }
  $('unlock').onsubmit = async event => {
    event.preventDefault(); if (busy) return; busy = true; $('unlock').querySelector('button').disabled = true;
    try {await request('/api/node-control/unlock', {key:$('key').value, remember:false}); authorized = true; if (await loadTargets()) say('Settings unlocked. Requests are sent only when you choose an action.');}
    catch (error) {say(error.message);} finally {$('key').value = ''; busy = false; $('unlock').querySelector('button').disabled = false; updateButtons();}
  };
  $('refresh').onclick = loadState;
  $('refreshTargets').onclick = loadTargets;
  $('targetPicker').onchange = () => chooseTarget($('targetPicker').value, true);
  $('activateTarget').onclick = () => chooseTarget(selectedTarget, true);
  $('download').onclick = async () => {
    if (busy || !authorized || !selectedTarget) return; busy = true; updateButtons();
    const id = selectedTarget, version = generation;
    try {
      const result = await request('/api/solar-control/report?target_id=' + encodeURIComponent(id));
      if (!selectionCurrent(id, version)) return;
      if (result.target_id !== id) throw new Error('Report belongs to another radio and was not downloaded.');
      const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], {type:'application/json'})); const link = el('a'); link.href = url; link.download = 'remote-admin-report-' + id.slice(1) + '.json'; document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {if (selectionCurrent(id, version)) say(error.message);} finally {busy = false; updateButtons();}
  };
  $('section').onchange = () => {if (dirty && !root.confirm('Discard unsaved edits and switch sections?')) {$('section').value = renderedSection; return;} renderEditor(true); sectionNote();};
  $('settings').addEventListener('input', () => {dirty = true; pending = null; updateButtons();});
  $('useLatest').onclick = () => {if (dirty && !root.confirm('Discard unsaved edits and use the newest saved report?')) return; renderEditor(true);};
  $('read').onclick = () => sendOnce({action:'solar_read', target_id:selectedTarget, section:$('section').value, request_id:uuid()});
  $('settings').onsubmit = async event => {
    event.preventDefault(); if (busy || $('preview').disabled) return;
    const id = selectedTarget, version = generation;
    try {
      const changes = collectChanges(readers); if (!Object.keys(changes).length) {say('No changes to review.'); return;}
      busy = true; updateButtons();
      const preview = await action({action:'solar_preview', target_id:selectedTarget, section:$('section').value, revision:rendered, changes});
      if (!selectionCurrent(id, version)) return;
      if (preview.target_id !== id) throw new Error('Preview belongs to a different radio. Prepare it again.');
      openReview({action:'solar_apply', target_id:selectedTarget, preview_id:preview.preview_id, request_id:uuid(), expires_at:preview.expires_at}, 'Review remote settings', (preview.changes || []).map(item => item.field + ': ' + JSON.stringify(item.before) + ' → ' + JSON.stringify(item.after)).join('\n'), preview.warning || 'Changing remote settings can interrupt communication, affect power use or reboot the radio. Explicitly request this section again to verify the result.');
    } catch (error) {if (selectionCurrent(id, version)) say(error.message);} finally {busy = false; updateButtons();}
  };
  $('operation').onchange = operationNote;
  $('operationForm').onsubmit = event => {
    event.preventDefault(); if ($('reviewOperation').disabled) return;
    try {
      const operation = $('operation').value, local = operation === 'reboot';
      const body = {action:'solar_operation', target_id:selectedTarget, operation, request_id:uuid()}; if (!local) body.node_id = nodeId($('operationNode').value);
      openReview(body, 'Review remote action', $('operation').selectedOptions[0].textContent + (body.node_id ? '\nEntry: ' + body.node_id : ''), $('operationNote').textContent + '\nAcknowledgment does not verify the resulting state.', ['ignore','remove_node','reboot'].includes(operation));
    } catch (error) {say(error.message);}
  };

  function renderContacts() {
    const picker=$('remoteContactNode');if(!picker)return;
    const previous=picker.value;picker.replaceChildren();const blank=el('option','Choose a cached contact');blank.value='';picker.append(blank);
    for(const contact of state?.contacts||[]){const option=el('option',contact.name+' · '+contact.node_id+(contact.eligible?'':' · '+contact.reason));option.value=contact.node_id;option.disabled=!contact.eligible;picker.append(option);}picker.value=previous;
  }
  $('remoteContactForm')?.addEventListener('submit',async event=>{
    event.preventDefault();if(busy||$('remoteContactPreview').disabled)return;
    const id=selectedTarget,version=generation;busy=true;updateButtons();
    try{
      const url=$('remoteContactUrl').value.trim(),contact=$('remoteContactNode').value;
      if(!url&&!contact)throw Error('Choose a cached contact or paste a contact link.');
      const body={action:'solar_contact_preview',target_id:id,...(url?{contact_url:url}:{node_id:contact})};
      const preview=await action(body);if(!selectionCurrent(id,version))return;
      if(preview.target_id!==id)throw Error('Contact preview belongs to a different remote radio.');
      const c=preview.contact;
      openReview({action:'solar_apply',target_id:id,preview_id:preview.preview_id,request_id:uuid(),expires_at:preview.expires_at},'Review remote contact',
        c.long_name+' ('+c.short_name+')\nContact: '+c.node_id+'\nKey fingerprint: '+c.public_key_fingerprint+'\nRole: '+c.role+' · Hardware: '+c.hardware,preview.warning,true);
      pending.contact_review=true;
      $('remoteContactStatus').textContent='Review the target and contact key. Nothing has been transmitted.';
    }catch(error){if(selectionCurrent(id,version))$('remoteContactStatus').textContent=error.message;}
    finally{busy=false;updateButtons();}
  });

  const cancelReview = () => {pending = null; $('confirm').close(); updateButtons();};
  $('cancel').onclick = cancelReview; $('confirm').addEventListener('cancel', () => {pending = null;});
  $('apply').onclick = async () => {
    if ($('apply').disabled || !pending) return;
    if (!$('confirmLabel').hidden && $('confirmNode').value.trim().toLowerCase() !== state.target_id) {$('confirmNode').setCustomValidity('Enter the remote radio ID shown above.'); $('confirmNode').reportValidity(); return;}
    const body = {...pending},contactReview=body.contact_review; delete body.contact_review; delete body.expires_at; pending = null; $('confirm').close(); await sendOnce(body); if(contactReview)$('remoteContactStatus').textContent='Check Recent requests for this contact request’s outcome before submitting it again.';
  };
  $('confirmNode').oninput = () => $('confirmNode').setCustomValidity('');
  document.addEventListener('visibilitychange', () => {if (visible() && authorized && state?.pending) loadState();});
  // This timer only reads saved collector state. It never requests radio data.
  setInterval(() => {updateButtons(); if (visible() && authorized && state?.pending && !busy && Date.now() - lastPoll >= 5000) loadState();}, 1000);
  operationNote();
  (async () => {
    try {const session = await request('/api/node-control/session'); if (!session.admin) {lock(); say('Unlock settings to read saved reports or request remote changes.'); return;} authorized = true; if (await loadTargets()) say('Saved reports loaded. Use Request from radio when you need fresh data.');}
    catch (error) {lock(); say(error.message);}
  })();
})(globalThis);
