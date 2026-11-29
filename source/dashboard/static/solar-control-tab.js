(() => {
  function init() {
    const nav = document.getElementById('dashboardTabs');
    const main = document.querySelector('main');
    if (!nav || !main || document.getElementById('dashboard-tab-remote-admin')) return;
    const button = document.createElement('button');
    button.type = 'button'; button.textContent = 'Remote Admin';
    button.id = 'dashboard-tab-remote-admin'; button.setAttribute('role', 'tab');
    button.setAttribute('aria-selected', 'false'); button.tabIndex = -1;
    button.setAttribute('aria-controls', 'dashboard-panel-remote-admin');
    const panel = document.createElement('section');
    panel.id = 'dashboard-panel-remote-admin'; panel.className = 'dashboard-panel';
    panel.hidden = true; panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', button.id);
    let frame;
    button.addEventListener('click', () => {
      main.querySelectorAll('.dashboard-panel').forEach(p => { p.hidden = p !== panel; });
      nav.querySelectorAll('[role="tab"]').forEach(b => {
        b.setAttribute('aria-selected', String(b === button)); b.tabIndex = b === button ? 0 : -1;
      });
      if (!frame) {
        frame = document.createElement('iframe'); frame.title = 'Remote administration';
        frame.src = '/remote-admin'; frame.style.cssText = 'display:block;width:100%;height:calc(100vh - 280px);min-height:650px;border:0;border-radius:12px';
        panel.append(frame);
      }
    });
    nav.addEventListener('click', event => {
      if (event.target.closest('[role="tab"]') !== button) {
        panel.hidden = true; button.setAttribute('aria-selected', 'false'); button.tabIndex = -1;
      }
    });
    nav.append(button); main.append(panel);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
