// firefly baton console prototypes: the shell, state switching and the interactions a static page can show.
// Query parameters: state=<name> shows a designed state, theme=light|dark, open=<dialog or sheet id> opens it,
// capture=1 hides the prototype bar (for dev visual capture), as=ana|ben|omar|ida signs the shell in as that fixture
// person, auth=old makes the console sign-in older than 15 minutes (step-up), stepup=1 shows the step-up panel of
// the dialog that open= opens, search=<text> opens the header search with that text (search=loading shows loading),
// as_of=<RFC 3339 time or journal position> shows the past moment with the time control's banner (R51.7), and
// tc=open|future|old opens the time control's popover, with a refusal when given.
// Fixture data only.
(() => {
  const params = new URLSearchParams(location.search);
  const root = document.documentElement;
  const body = document.body;
  const theme = params.get('theme');
  if (theme === 'dark' || theme === 'light') root.dataset.theme = theme;

  const icon = (name, cls = 'i') => `<svg class="${cls}" aria-hidden="true" focusable="false"><use href="#i-${name}"/></svg>`;
  const nav = [
    ['Now', [['board', 'Board', 'radio', 'board.html'], ['inbox', 'Inbox', 'inbox', 'inbox.html', {ben: 1}[params.get('as') || body.dataset.reader] ?? 5]]],
    ['Payments', [['project', 'Overview', 'folder-kanban', 'project.html'], ['claims', 'Claims map', 'folder-tree', 'claims.html'],
      ['items', 'Work items', 'list-checks', 'items.html'], ['plans', 'Plans', 'file-text', 'plans.html'],
      ['trace', 'Trace', 'waypoints', 'trace.html'], ['lessons', 'Lessons', 'lightbulb', 'lessons.html'], ['policy', 'Policy', 'sliders-horizontal', 'policy.html']]],
    ['Acme', [['members', 'Members', 'users', 'members.html'], ['devices', 'Devices and connectors', 'laptop', 'devices.html'],
      ['data', 'Data requests', 'file-lock', 'data-requests.html'], ['definitions', 'Types and playbooks', 'layers', 'definitions.html']]],
  ];
  const here = body.dataset.nav;
  const readers = {lea: ['LP', 'Lea Park'], ana: ['AR', 'Ana Ruiz'], ben: ['BO', 'Ben Okafor'], omar: ['OH', 'Omar Haddad'], ida: ['IN', 'Ida Novak']};
  const [initials, readerName] = readers[params.get('as') || body.dataset.reader || 'lea'] || readers.lea;
  const inboxCount = {ben: 1}[params.get('as') || body.dataset.reader] ?? 5;
  if (params.get('auth') === 'old') root.dataset.auth = 'old';
  const sideHtml = nav.map(([group, items]) => `<h2>${group}</h2><ul>${items.map(([id, label, ic, href, count]) =>
    `<li><a href="${href}"${id === here ? ' aria-current="page"' : ''}>${icon(ic, 'i i-20')}<span>${label}</span>${count ? `<span class="count" aria-label="${count} waiting">${count}</span>` : ''}</a></li>`).join('')}</ul>`).join('');

  const top = document.querySelector('[data-shell-top]');
  if (top) {
    top.className = 'top';
    top.innerHTML = `
      <button class="iconbtn menu-btn" type="button" aria-label="Open the menu" aria-controls="drawer" aria-expanded="false" data-drawer>${icon('menu', 'i i-20')}</button>
      <a class="lockup" href="board.html" aria-label="firefly baton, go to the board"><img class="light" src="../../../brand/logos/firefly-baton-compact-color.svg" alt=""><img class="dark" src="../../../brand/logos/firefly-baton-compact-reversed.svg" alt=""><img class="sym light" src="../../../brand/logos/baton-symbol-color.svg" alt=""><img class="sym dark" src="../../../brand/logos/baton-symbol-reversed.svg" alt=""></a>
      <button class="switcher" type="button" aria-haspopup="listbox" aria-label="Project: acme/payments. Change project">${icon('folder-kanban')}<code>acme/payments</code>${icon('chevron-down')}</button>
      <label class="search">${icon('search')}<span class="vh">Search</span><input type="search" placeholder="Search items, plans, notes" data-search><kbd aria-hidden="true">/</kbd></label>
      <span class="spacer"></span>
      <span class="live" data-live="live" role="status"><span class="pulse" aria-hidden="true"></span><span data-live-text>Live</span></span>
      <a class="iconbtn" href="inbox.html" aria-label="Inbox, ${inboxCount} waiting">${icon('inbox', 'i i-20')}<span class="count" aria-hidden="true">${inboxCount}</span></a>
      <button class="iconbtn" type="button" aria-haspopup="menu"><span class="avatar" role="img" aria-label="${readerName}">${initials}</span><span class="vh">, person menu</span></button>`;
    setupSearch(top);
  }
  const side = document.querySelector('[data-shell-side]');
  if (side) {
    side.className = 'side';
    side.setAttribute('aria-label', 'Main');
    side.innerHTML = sideHtml;
    const drawer = document.createElement('dialog');
    drawer.className = 'drawer';
    drawer.id = 'drawer';
    drawer.setAttribute('aria-label', 'Menu');
    drawer.innerHTML = `<div class="sheet-head"><h2>Menu</h2><button class="iconbtn" type="button" aria-label="Close the menu" data-close autofocus>${icon('x', 'i i-20')}</button></div><nav class="side" aria-label="Main">${sideHtml}</nav>`;
    body.append(drawer);
  }

  // ------------------------------------------------------------ states
  const stateEls = [...document.querySelectorAll('[data-state]')];
  const states = [];
  for (const el of stateEls) for (const s of el.dataset.state.split(' ')) if (!states.find(x => x[0] === s)) states.push([s, el.dataset.label || s]);
  for (const el of document.querySelectorAll('[data-state-label]')) {
    const [s, label] = el.dataset.stateLabel.split('|');
    const found = states.find(x => x[0] === s);
    if (found) found[1] = label;
  }
  const asOf = params.get('as_of');
  if (asOf) root.dataset.asOf = asOf;
  // Links between the five past-moment screens keep the moment: the sidebar's Board, Claims map and Trace, and the
  // lockup (the board). Every other link drops it and opens at now.
  if (asOf) for (const a of document.querySelectorAll('.side a, a.lockup')) {
    const href = a.getAttribute('href') || '';
    if (!/^(board|claims|trace)\.html$/.test(href)) continue;
    a.setAttribute('href', `${href}?as_of=${encodeURIComponent(asOf)}`);
  }
  const pastState = states.find(x => x[0] === 'past' || x[0].endsWith('-past'));
  const initial = params.get('state') || (asOf && pastState ? pastState[0] : (states[0] && states[0][0]));
  function showState(name) {
    for (const el of stateEls) el.hidden = !el.dataset.state.split(' ').includes(name);
    body.dataset.current = name;
    const study = /^study/.test(name) || params.get('project') === 'fee-pricing' || body.dataset.project === 'fee-pricing';
    for (const c of document.querySelectorAll('.switcher code')) c.textContent = study ? 'acme/fee-pricing' : 'acme/payments';
    for (const b of document.querySelectorAll('.switcher')) b.setAttribute('aria-label', `Project: ${study ? 'acme/fee-pricing' : 'acme/payments'}. Change project`);
    for (const nav of document.querySelectorAll('.side')) { const h = nav.querySelectorAll('h2')[1]; if (h) h.textContent = study ? 'Fee pricing study' : 'Payments'; }
    for (const el of document.querySelectorAll('[data-current-in]')) { if (el.dataset.currentIn.split(' ').includes(name)) el.setAttribute('aria-current', 'true'); else el.removeAttribute('aria-current'); }
    // A state that is a later moment of the fixture may name its own inbox count (data-inbox-count on a shown element).
    const own = stateEls.find(el => !el.hidden && el.dataset.inboxCount);
    const n = own ? own.dataset.inboxCount : String(inboxCount);
    for (const a of document.querySelectorAll('a[href="inbox.html"]')) {
      const c = a.querySelector('.count');
      if (!c) continue;
      c.textContent = n;
      if (c.hasAttribute('aria-label')) c.setAttribute('aria-label', `${n} waiting`);
      if (a.classList.contains('iconbtn')) a.setAttribute('aria-label', `Inbox, ${n} waiting`);
    }
    for (const f of document.querySelectorAll('[data-readonly-in]')) for (const fs of f.querySelectorAll('fieldset')) fs.disabled = f.dataset.readonlyIn.split(' ').includes(name);
    const live = document.querySelector('[data-live]');
    if (live) {
      const map = {reconnecting: ['reconnecting', 'Reconnecting…'], offline: ['offline', 'Offline'], stale: ['reconnecting', 'Reconnecting…']};
      const [mode, text] = root.dataset.asOf ? ['paused', 'Paused'] : (map[name] || ['live', 'Live']);
      if (root.dataset.asOf) live.title = `Showing ${moment().label}, not live`;
      live.dataset.live = mode;
      live.querySelector('[data-live-text]').textContent = text;
    }
  }
  // ------------------------------------------------------------ time control (R51.7): fixture moments only
  function moment() {
    const known = {
      '2026-12-20T17:00:00+01:00': ['Dec 20, 17:00', '1,204,330'], '1204330': ['Dec 20, 17:00', '1,204,330'],
      '2026-12-21T10:05:00+01:00': ['Dec 21, 10:05', '1,204,912'], '1204912': ['Dec 21, 10:05', '1,204,912'],
      '2026-12-18T17:00:00+01:00': ['Dec 18, 17:00', '1,198,044'],
      '2026-12-15T17:00:00+01:00': ['Dec 15, 17:00', '1,180,207'],
      '2026-12-16T09:12:00+01:00': ['Dec 16, 09:12', '1,181,560'],
    };
    const [label, position] = known[root.dataset.asOf] || ['Dec 20, 17:00', '1,204,330'];
    return {label, position};
  }
  const nowHref = () => { const u = new URL(location); u.searchParams.delete('as_of'); u.searchParams.delete('tc'); u.searchParams.delete('state'); return u.pathname.split('/').pop() + u.search; };
  if (asOf) {
    const {label, position} = moment();
    const noun = body.dataset.asofNoun || 'Payments';
    const banner = document.createElement('section');
    banner.className = 'asof';
    banner.setAttribute('aria-label', 'Past moment');
    banner.innerHTML = `${icon('history', 'i i-20')}<p class="grow"><b>As of ${label} (journal position ${position}).</b> This is ${noun} as it was then; nothing here can be changed.</p><button class="btn" type="button" popovertarget="tc-pop">Pick another moment</button><a class="btn" href="${nowHref()}">Back to now</a>`;
    top?.after(banner);
    const measure = () => root.style.setProperty('--layout-as-of', `${banner.offsetHeight}px`);
    measure();
    new ResizeObserver(measure).observe(banner);
    for (const el of document.querySelectorAll('[data-past-moment]')) el.textContent = label;
  }
  for (const slot of document.querySelectorAll('[data-time-control]')) {
    const label = asOf ? moment().label : 'Now';
    slot.outerHTML = `<button class="btn tc" type="button" popovertarget="tc-pop" aria-label="Show a past moment, now showing ${asOf ? label : 'the present'}">${icon('history')}<span class="tc-label">${label}</span>${icon('chevron-down')}</button>`;
  }
  if (document.querySelector('.tc') || asOf) {
    const tc = params.get('tc');
    const pop = document.createElement('div');
    pop.id = 'tc-pop';
    pop.className = 'tc-pop';
    pop.setAttribute('popover', 'auto');
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-labelledby', 'tc-title');
    const err = tc === 'future' ? `<p class="err" role="alert">${icon('circle-x')}<span>Pick a moment before now. baton cannot show what has not happened yet.</span></p>`
      : tc === 'old' ? `<p class="err" role="alert">${icon('circle-x')}<span>baton keeps 13 months, so the oldest moment it can show is Nov 21, 2025, 10:42. Pick a later moment.</span></p><p><a href="#">Show Nov 21, 2025, 10:42</a></p>` : '';
    const dateVal = tc === 'future' ? '2026-12-22' : tc === 'old' ? '2024-12-20' : '2026-12-20';
    const here = new URL(location); here.searchParams.delete('tc'); here.searchParams.delete('state'); here.searchParams.set('as_of', '2026-12-20T17:00:00+01:00');
    pop.innerHTML = `<h2 id="tc-title">Show a past moment</h2><div class="stack">
      <div class="row2"><label class="field">Date<input type="date" id="tc-date" value="${dateVal}" autofocus></label><label class="field">Time<input type="time" id="tc-time" value="17:00"></label></div>
      <p class="zone">Times are in your time zone, CET.</p>
      <label class="field">Or a journal position<input type="text" inputmode="numeric" id="tc-pos" placeholder="1204330"></label>
      <div class="quick" role="group" aria-label="Quick picks"><span class="muted">Quick picks</span><a href="#">1 hour ago</a><a href="#">Today at 00:00</a><a href="${here.pathname.split('/').pop() + here.search}">Yesterday at 17:00</a></div>
      ${err}
      ${tc === 'old' ? '' : '<p class="sub">baton keeps 13 months: from Nov 21, 2025, 10:42.</p>'}
      <div class="actions">${asOf ? `<a class="btn" href="${nowHref()}">Back to now</a>` : ''}<a class="btn primary" href="${here.pathname.split('/').pop() + here.search}">Show this moment</a></div></div>`;
    body.append(pop);
    for (const b of document.querySelectorAll('[popovertarget="tc-pop"]')) b.setAttribute('aria-expanded', 'false');
    pop.addEventListener('toggle', e => { for (const b of document.querySelectorAll('[popovertarget="tc-pop"]')) b.setAttribute('aria-expanded', String(e.newState === 'open')); });
    if (tc) requestAnimationFrame(() => { const opener = document.querySelector('.tc') || document.querySelector('[popovertarget="tc-pop"]'); try { pop.showPopover({source: opener}); } catch { pop.showPopover(); } });
  }

  if (states.length) showState(initial);
  if (asOf) setTimeout(() => announce(`Showing ${body.dataset.asofNoun || 'Payments'} as of ${moment().label}. Actions are off.`), 0);

  // ------------------------------------------------------------ prototype bar
  // capture=1 lasts for the tab, so a journey walked by clicking links keeps the prototype bar hidden.
  if (params.get('capture') === '1') sessionStorage.setItem('baton-proto-capture', '1');
  if (params.get('capture') !== '1' && sessionStorage.getItem('baton-proto-capture') !== '1') {
    const bar = document.createElement('div');
    bar.className = 'proto-bar';
    bar.setAttribute('role', 'region');
    bar.setAttribute('aria-label', 'Prototype controls');
    bar.innerHTML = `<strong>Prototype</strong>${states.length > 1 ? `<label>State <select data-proto-state>${states.map(([s, l]) => `<option value="${s}"${s === initial ? ' selected' : ''}>${l}</option>`).join('')}</select></label>` : ''}<label>Theme <select data-proto-theme><option value="">System</option><option value="light">Light</option><option value="dark">Dark</option></select></label><a href="index.html">All screens</a>`;
    body.append(bar);
    bar.querySelector('[data-proto-theme]').value = root.dataset.theme || '';
    bar.querySelector('[data-proto-theme]').addEventListener('change', e => { if (e.target.value) root.dataset.theme = e.target.value; else delete root.dataset.theme; });
    const sel = bar.querySelector('[data-proto-state]');
    if (sel) sel.addEventListener('change', e => { showState(e.target.value); const u = new URL(location); u.searchParams.set('state', e.target.value); history.replaceState(null, '', u); });
  }

  // ------------------------------------------------------------ live region and toast
  const announcer = document.createElement('div');
  announcer.className = 'vh';
  announcer.setAttribute('aria-live', 'polite');
  body.append(announcer);
  let lastAnnounce = 0;
  function announce(text) {
    const now = Date.now();
    if (now - lastAnnounce < 10000) return;
    lastAnnounce = now;
    announcer.textContent = text;
  }
  function toast(text) {
    document.querySelector('.toast')?.remove();
    const t = document.createElement('div');
    t.className = 'toast';
    t.setAttribute('role', 'status');
    t.innerHTML = `${icon('circle-check')}<span></span>`;
    t.querySelector('span').textContent = text;
    body.append(t);
    let timer = setTimeout(() => t.remove(), 6000);
    t.addEventListener('mouseenter', () => clearTimeout(timer));
    t.addEventListener('mouseleave', () => { timer = setTimeout(() => t.remove(), 6000); });
  }
  window.batonProto = {announce, toast, showState};

  // ------------------------------------------------------------ sheets and dialogs
  const narrow = () => matchMedia('(max-width: 1099px)').matches;
  function openSheet(d) {
    for (const other of document.querySelectorAll('dialog.sheet[open]')) if (other !== d) other.close();
    if (d.open) return;
    if (narrow()) d.showModal(); else { d.show(); body.classList.add('sheet-open'); d.addEventListener('close', () => body.classList.remove('sheet-open'), {once: true}); }
    d.querySelector('h2')?.setAttribute('tabindex', '-1');
    d.querySelector('h2')?.focus();
  }
  document.addEventListener('click', e => {
    const opener = e.target.closest('[data-open]');
    if (opener) {
      const d = document.getElementById(opener.dataset.open);
      if (d) { e.preventDefault(); d.classList.contains('sheet') ? openSheet(d) : d.showModal(); d.returnFocusTo = opener; }
      return;
    }
    const tog = e.target.closest('[data-toggle]');
    if (tog) {
      const panel = document.getElementById(tog.dataset.toggle);
      panel.hidden = !panel.hidden;
      for (const b of document.querySelectorAll(`[aria-controls="${panel.id}"]`)) b.setAttribute('aria-expanded', String(!panel.hidden));
      if (!panel.hidden) panel.querySelector('textarea, input')?.focus();
      else document.querySelector(`[aria-controls="${panel.id}"]`)?.focus();
      return;
    }
    const drawerBtn = e.target.closest('[data-drawer]');
    if (drawerBtn) { const d = document.getElementById('drawer'); d.showModal(); drawerBtn.setAttribute('aria-expanded', 'true'); d.addEventListener('close', () => drawerBtn.setAttribute('aria-expanded', 'false'), {once: true}); return; }
    const closer = e.target.closest('[data-close]');
    if (closer) { const d = closer.closest('dialog'); d.close(); d.returnFocusTo?.focus(); return; }
    const stepBtn = e.target.closest('[data-stepup]');
    if (stepBtn && !stepBtn.disabled && root.dataset.auth === 'old') { showStepup(stepBtn.closest('form, dialog')); return; }
    const back = e.target.closest('[data-stepup-back]');
    if (back) { hideStepup(back.closest('form, dialog')); return; }
    const fresh = e.target.closest('[data-stepup-signin]');
    if (fresh) { delete root.dataset.auth; const f = fresh.closest('form, dialog'); hideStepup(f); const note = f.querySelector('[data-restored]'); if (note) note.hidden = false; f.querySelector('[data-stepup]')?.focus(); return; }
    const done = e.target.closest('[data-toast]');
    if (done && !done.disabled) {
      const d = done.closest('dialog');
      if (d) d.close();
      const inPlace = done.closest('[id][hidden], [data-validate][id]');
      if (inPlace && !d) inPlace.hidden = true;
      toast(done.dataset.toast);
      if (done.dataset.then) showState(done.dataset.then);
      return;
    }
    const copy = e.target.closest('[data-copy]');
    if (copy) { navigator.clipboard?.writeText(copy.dataset.copy).catch(() => {}); copy.querySelector('span').textContent = 'Copied'; announcer.textContent = 'Copied. Run it in your terminal.'; setTimeout(() => { copy.querySelector('span').textContent = 'Copy'; }, 2000); return; }
    const pick = e.target.closest('[data-pick]');
    if (pick) {
      e.preventDefault();
      const group = pick.closest('[data-picks]');
      for (const p of group.querySelectorAll('[data-pick]')) p.setAttribute('aria-current', String(p === pick));
      for (const panel of document.querySelectorAll(`[data-pane="${group.dataset.picks}"]`)) panel.hidden = panel.id !== pick.dataset.pick;
      const target = document.getElementById(pick.dataset.pick);
      if (target) { if (narrow() && target.tagName === 'DIALOG') openSheet(target); else { const h = target.querySelector('h2'); h?.setAttribute('tabindex', '-1'); h?.focus(); } }
    }
  });
  // Reason fields: count characters and enable the action when the rules hold.
  function validate(form) {
    for (const btn of form.querySelectorAll('[data-requires]')) {
      const ok = btn.dataset.requires.split(' ').every(id => {
        const el = document.getElementById(id);
        if (!el || el.closest('[hidden]')) return true;
        if (el.type === 'checkbox') return el.checked;
        return el.value.trim().length >= Number(el.dataset.min || 1);
      });
      btn.disabled = !ok;
    }
  }
  document.addEventListener('input', e => {
    const el = e.target;
    if (el.dataset.min) {
      const out = document.querySelector(`[data-counter-for="${el.id}"]`);
      const n = el.value.trim().length, min = Number(el.dataset.min), max = Number(el.dataset.max || 0);
      if (out) { out.textContent = n < min ? `${min - n} more characters` : `${max - n} left`; out.dataset.short = String(n < min); }
    }
    const form = el.closest('dialog, form, [data-validate]');
    if (form) validate(form);
  });
  document.addEventListener('change', e => { const form = e.target.closest('dialog, form, [data-validate]'); if (form) validate(form); });
  for (const f of document.querySelectorAll('dialog, [data-validate]')) validate(f);

  // ------------------------------------------------------------ tree (ARIA tree pattern)
  for (const tree of document.querySelectorAll('[role="tree"]')) {
    const items = () => [...tree.querySelectorAll('[role="treeitem"]')].filter(it => !it.parentElement.closest('[role="treeitem"][aria-expanded="false"]'));
    const all = [...tree.querySelectorAll('[role="treeitem"]')];
    all.forEach((it, i) => it.tabIndex = it.getAttribute('aria-selected') === 'true' || (i === 0 && !tree.querySelector('[aria-selected="true"]')) ? 0 : -1);
    const focus = it => { all.forEach(x => x.tabIndex = -1); it.tabIndex = 0; it.focus(); };
    const select = it => { all.forEach(x => x.setAttribute('aria-selected', 'false')); it.setAttribute('aria-selected', 'true'); if (it.dataset.claim) { for (const p of document.querySelectorAll('[data-pane="claim"]')) p.hidden = p.id !== it.dataset.claim; if (narrow()) { const d = document.getElementById(it.dataset.claim); if (d && d.tagName === 'DIALOG') openSheet(d); } } };
    const toggle = it => { if (it.hasAttribute('aria-expanded')) it.setAttribute('aria-expanded', String(it.getAttribute('aria-expanded') !== 'true')); };
    tree.addEventListener('click', e => { const it = e.target.closest('[role="treeitem"]'); if (!it || e.target.closest('.claim')) return; const twisty = e.target.closest('.twisty'); if (twisty) toggle(it); else { select(it); } focus(it); e.stopPropagation(); });
    tree.addEventListener('keydown', e => {
      const it = e.target.closest('[role="treeitem"]'); if (!it) return;
      const vis = items(); const i = vis.indexOf(it);
      const key = e.key;
      if (key === 'ArrowDown' && vis[i + 1]) focus(vis[i + 1]);
      else if (key === 'ArrowUp' && vis[i - 1]) focus(vis[i - 1]);
      else if (key === 'Home') focus(vis[0]);
      else if (key === 'End') focus(vis[vis.length - 1]);
      else if (key === 'ArrowRight') { if (it.getAttribute('aria-expanded') === 'false') toggle(it); else if (it.getAttribute('aria-expanded') === 'true') { const c = it.querySelector('[role="treeitem"]'); if (c) focus(c); } }
      else if (key === 'ArrowLeft') { if (it.getAttribute('aria-expanded') === 'true') toggle(it); else { const p = it.parentElement.closest('[role="treeitem"]'); if (p) focus(p); } }
      else if (key === 'Enter' || key === ' ') select(it);
      else if (key.length === 1 && /\S/.test(key)) { const next = vis.slice(i + 1).concat(vis.slice(0, i)).find(x => x.querySelector('.name')?.textContent.trim().toLowerCase().startsWith(key.toLowerCase())); if (next) focus(next); }
      else return;
      e.preventDefault();
    });
  }

  // ------------------------------------------------------------ keyboard shortcuts
  let pendingG = false;
  document.addEventListener('keydown', e => {
    if (e.target.closest('input, textarea, select, [contenteditable]') || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === '/') { const s = document.querySelector('[data-search]'); if (s && s.offsetParent) { e.preventDefault(); s.focus(); } return; }
    if (pendingG) {
      pendingG = false;
      const to = {b: 'board.html', i: 'inbox.html', c: 'claims.html', w: 'items.html', t: 'trace.html'}[e.key];
      if (to) location.href = to;
      return;
    }
    if (e.key === 'g') { pendingG = true; setTimeout(() => { pendingG = false; }, 1200); }
  });

  // ------------------------------------------------------------ step-up sign-in (ADR 0024): the action waits for a
  // fresh sign-in, keeps what was typed, and comes back to the same dialog.
  function showStepup(form) {
    const panel = form.querySelector('[data-stepup-panel]');
    if (!panel) return;
    for (const a of form.querySelectorAll('.actions[data-stepup-hide]')) a.hidden = true;
    panel.hidden = false;
    panel.querySelector('h2')?.setAttribute('tabindex', '-1');
    panel.querySelector('h2')?.focus();
  }
  function hideStepup(form) {
    const panel = form.querySelector('[data-stepup-panel]');
    if (panel) panel.hidden = true;
    for (const a of form.querySelectorAll('.actions[data-stepup-hide]')) a.hidden = false;
  }

  // ------------------------------------------------------------ header search (R25.7): fixture results only
  function setupSearch(top) {
    const input = top.querySelector('[data-search]');
    const label = input.closest('.search');
    const panel = document.createElement('div');
    panel.className = 'search-panel';
    panel.id = 'search-results';
    panel.hidden = true;
    panel.setAttribute('role', 'region');
    panel.setAttribute('aria-label', 'Search results');
    top.append(panel);
    input.setAttribute('aria-controls', panel.id);
    const esc = t => t.replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
    const hit = (text, q) => esc(text).replace(new RegExp(`(${q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'ig'), '<mark>$1</mark>');
    const data = [
      ['Work items', 'list-checks', [['item.html', 'T-ihu5cyodam75 Refunds API', 'In progress · Ana Ruiz'], ['item.html', 'F-ihu5bb20xqpm Partial refunds', 'Ready · in Refunds API']]],
      ['Comments', 'message-square-text', [['item.html', 'Ana Ruiz in Refund webhook retries', '“Retries need the refund id as the idempotency key.”']]],
      ['Handoff notes', 'folder-kanban', [['project.html#current-state', 'Payments · Current state', '“The refund handler is split into three services behind the same route.”']]],
      ['Plans', 'file-text', [['plans.html', 'Refunds redesign', 'Spec · Draft, version 5']]],
      ['Lessons', 'lightbulb', [['lessons.html', 'Load the ledger fixture before the refund tests', 'Imported · waits for confirmation']]],
    ];
    function render(q) {
      const shown = q.trim();
      if (!shown) { panel.hidden = true; return; }
      panel.hidden = false;
      if (shown === 'loading') { panel.innerHTML = `<p class="msg" role="status">Searching for “refunds”…</p>`; return; }
      const groups = data.map(([g, ic, rows]) => [g, ic, rows.filter(r => (r[1] + ' ' + r[2]).toLowerCase().includes(shown.toLowerCase()))]).filter(g => g[2].length);
      const n = groups.reduce((a, g) => a + g[2].length, 0);
      if (!n) { panel.innerHTML = `<p class="msg" role="status">Nothing in items, comments, notes, plans or lessons you can see matches “${esc(shown)}”.</p><p class="foot">Check the spelling, or search for an id such as <code>T-ihu5cyodam75</code>.</p>`; announcer.textContent = 'No results.'; return; }
      panel.innerHTML = groups.map(([g, ic, rows]) => `<h2>${g} (${rows.length})</h2><ul>${rows.map(([href, title, sum]) => `<li><a href="${href}">${icon(ic)}<span class="what">${hit(title, shown)}<span class="sum">${hit(sum, shown)}</span></span><span class="proj">Payments</span></a></li>`).join('')}</ul>`).join('') +
        `<p class="foot">${n} results. Search shows only what you may see: items, comments, handoff notes, plans and lessons of your projects.</p>`;
      announcer.textContent = `${n} results.`;
    }
    const place = () => { panel.style.left = `${label.offsetLeft}px`; };
    input.addEventListener('input', () => { place(); render(input.value); });
    input.addEventListener('focus', () => { if (input.value) { place(); render(input.value); } });
    input.addEventListener('keydown', e => { if (e.key === 'Escape') { input.value = ''; render(''); } else if (e.key === 'ArrowDown') { const a = panel.querySelector('a'); if (a) { e.preventDefault(); a.focus(); } } });
    panel.addEventListener('keydown', e => { if (e.key === 'Escape') { render(''); input.focus(); } });
    const start = params.get('search');
    if (start) { input.value = start === 'loading' ? 'refunds' : start; requestAnimationFrame(() => { place(); render(start); }); }
  }

  // ------------------------------------------------------------ open on load (captures)
  const open = params.get('open');
  if (open) { const d = document.getElementById(open); if (d) { d.classList.contains('sheet') ? openSheet(d) : d.showModal(); if (params.get('stepup') === '1') showStepup(d.querySelector('form') || d); } }
})();
