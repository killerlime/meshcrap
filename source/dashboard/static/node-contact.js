(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const form = $('contactImportForm');
  if (!form) return;
  const input = $('contactImportUrl'), panel = $('contactPreview');
  const details = $('contactDetails'), note = $('contactNotes'), output = $('contactImportStatus');
  const apply = $('contactApplyButton'), check = $('contactStatusButton');
  const config = $('contactImportCard')?.dataset || {};
  const actionUrl = config.actionUrl || '/api/node-control/action';
  const receivers = {
    '/api/node-control/action': {label:'Receiver', storageKey:'receiver-contact-import-request'},
    '/api/secondary-control/action': {label:'Secondary radio', storageKey:'secondary-contact-import-request'}
  };
  const receiver = Object.hasOwn(receivers, actionUrl) ? receivers[actionUrl] : null;
  if (!receiver || (config.storageKey && config.storageKey !== receiver.storageKey)) {
    output.textContent = 'Contact import is unavailable because this page has an invalid receiver configuration.';
    form.addEventListener('submit', event => event.preventDefault());
    for (const button of [$('contactPreviewButton'), $('contactCancelButton'), apply, check]) button.disabled = true;
    return;
  }
  const receiverLabel = config.receiverLabel || receiver.label;
  const storageKey = config.storageKey || receiver.storageKey;
  apply.textContent = 'Add to ' + receiverLabel;
  let preview = null, busy = false, requestId = null;
  try { requestId = sessionStorage.getItem(storageKey); } catch (_) {}
  const show = text => { output.textContent = text; };
  function setBusy(value) {
    busy = value;
    $('contactPreviewButton').disabled = value;
    $('contactCancelButton').disabled = value;
    apply.disabled = value || !preview?.allowed || preview?.duplicate;
    check.disabled = value;
  }
  function remember(id) {
    requestId = id;
    try { sessionStorage.setItem(storageKey, id); } catch (_) {}
    check.hidden = false;
  }
  async function action(body) {
    const response = await fetch(actionUrl, {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify(body), cache: 'no-store', signal: AbortSignal.timeout(15000)
    });
    const result = await response.json();
    if (!response.ok || result.ok === false) throw new Error(result.error || 'Contact action could not be completed.');
    return result.data || result;
  }
  function row(label, value) {
    const dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = label; dd.textContent = value;
    dd.style.cssText = 'margin:0 0 12px;overflow-wrap:anywhere';
    details.append(dt, dd);
  }
  function render(value) {
    const savedRequest = value.pending_request_id || value.confirmed_request_id;
    if (savedRequest) remember(savedRequest);
    details.replaceChildren();
    row('Name', value.long_name + ' (' + value.short_name + ')');
    row('Node', value.node_id);
    row('Add to', receiverLabel + ' · ' + value.receiver_id);
    row('Hardware / role', value.hardware + ' / ' + value.role);
    row('Public-key fingerprint (SHA-256)', value.has_public_key ? value.public_key_fingerprint : 'No public key in this link');
    note.textContent = value.reason || 'Adds this contact to ' + receiverLabel + ' without marking its key as manually verified. The import will not count as a received packet. Storage confirmation may wait until the next normal reconnection.';
    if (!value.has_public_key) note.textContent += ' Encrypted direct messaging needs a public key.';
    panel.hidden = false;
    show(value.duplicate ? 'This contact is already present. Nothing needs to be changed.' : value.allowed ? 'Review the identity above, then choose Add to ' + receiverLabel + '.' : value.reason);
  }
  function resetPreview() { preview = null; panel.hidden = true; details.replaceChildren(); setBusy(busy); }
  input.addEventListener('input', resetPreview);
  $('contactCancelButton').addEventListener('click', () => { resetPreview(); show('Contact import cancelled.'); });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    const url = input.value.trim();
    resetPreview(); setBusy(true); show('Checking the contact link…');
    try {
      const value = await action({action:'contact_preview',url});
      if (input.value.trim() !== url) { show('The link changed. Preview it again.'); return; }
      preview = {...value, url}; render(value);
    } catch (error) { show(error.message); }
    finally { setBusy(false); }
  });
  apply.addEventListener('click', async () => {
    if (busy || !preview?.allowed || preview.duplicate) return;
    if (input.value.trim() !== preview.url) { resetPreview(); show('The link changed. Preview it again.'); return; }
    const selected = preview;
    const bytes = new Uint8Array(16); crypto.getRandomValues(bytes);
    const id = [...bytes].map(v => v.toString(16).padStart(2,'0')).join('');
    remember(id); resetPreview(); setBusy(true); show('Submitting the contact to ' + receiverLabel + '…');
    try {
      const result = await action({action:'contact_import',url:selected.url,receiver_id:selected.receiver_id,revision:selected.revision,request_id:id});
      input.value = ''; show(result.message);
      if (result.status === 'confirmed' && typeof window.refreshNodeControl === 'function') await window.refreshNodeControl();
    } catch (error) {
      input.value = '';
      show(error.message + ' The import was not retried. Use Check saved contact before submitting again.');
    } finally { setBusy(false); }
  });
  check.hidden = !requestId;
  check.addEventListener('click', async () => {
    if (busy || !requestId) return;
    setBusy(true); show('Checking the collector’s saved contact status…');
    try {
      const result = await action({action:'contact_status',request_id:requestId});
      show(result.message);
      if (result.status === 'confirmed' && typeof window.refreshNodeControl === 'function') await window.refreshNodeControl();
    } catch (error) { show(error.message); }
    finally { setBusy(false); }
  });
  setBusy(false);
})();
