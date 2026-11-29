/* Only refresh displayed features; return immediately when reopened. */
(() => {
  if (window.MeshcrapPoll) return;
  const tasks = [];
  let timer;
  function visible(task) {
    const element = document.getElementById(task.id);
    return !document.hidden && (!window.frameElement || window.frameElement.getClientRects().length > 0) && (typeof navigator === 'undefined' || navigator.onLine !== false) && element && element.getClientRects().length > 0 && task.enabled();
  }
  async function run(task) {
    if (task.busy || !visible(task)) return;
    const requested = task.requested;
    task.busy = true;
    try { await task.load(); }
    catch (error) { console.error('Refresh failed', task.id, error); }
    finally { task.busy = false; task.due = task.requested === requested ? Date.now() + task.interval : 0; }
  }
  function assess() {
    for (const task of tasks) {
      const shown = Boolean(visible(task));
      if (shown && !task.shown) {task.requested++; task.due = 0; run(task);}
      task.shown = shown;
    }
  }
  window.MeshcrapPoll = {watch(id, load, interval, enabled = () => true) {
    if (tasks.some(task => task.id === id && task.load === load)) return;
    const task = {id, load, enabled, interval, due:0, busy:false, shown:false, requested:0};
    tasks.push(task);
    // One clock for all visible features, measured after each completed load.
    if (!timer) timer = setInterval(() => {
      // Parent iframe visibility changes are outside this document observer.
      assess();
      for (const task of tasks) if (Date.now() >= task.due) run(task);
    }, 1000);
    if (document.readyState !== 'loading') assess();
  }};
  function start() {
    new MutationObserver(assess).observe(document.body, {subtree:true, attributes:true, attributeFilter:['hidden','class','style']});
    assess();
  }
  document.addEventListener('visibilitychange', assess);
  window.addEventListener('online', assess);
  window.addEventListener('offline', assess);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
