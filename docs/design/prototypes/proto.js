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
  // Projects the prototypes show. The switcher names the project by its title; its key stays in the URL.
  const projects = {
    'eu-fee-launch': ['EU fee launch', 'acme/eu-fee-launch'],
    'fee-pricing': ['Fee pricing study', 'acme/fee-pricing'],
    payments: ['Payments', 'acme/payments'],
  };
  // EU fee launch is the first fixture everywhere (D136); a state whose name starts with pay- shows Payments.
  const projectOf = name => (/^pay/.test(name || '') || params.get('project') === 'payments') ? 'payments' : (params.get('project') || body.dataset.project || 'eu-fee-launch');
  // The sidebar in three groups, in the order of a working day. The project and organization groups collapse; the
  // group of the current page always opens.
  const nav = [
    ['now', 'Now', [['board', 'Board', 'radio', 'board.html'], ['mine', 'My work', 'square-kanban', 'work.html?scope=mine'], ['inbox', 'Inbox', 'inbox', 'inbox.html', {ben: 1, tom: 0}[params.get('as') || body.dataset.reader] ?? 6]]],
    ['project', '', [['project', 'Overview', 'folder-kanban', 'project.html'], ['work', 'Work', 'list-checks', 'work.html'], ['plans', 'Plans', 'file-text', 'plans.html'],
      ['claims', 'Claims map', 'folder-tree', 'claims.html'], ['trace', 'Trace', 'waypoints', 'trace.html'], ['lessons', 'Lessons', 'lightbulb', 'lessons.html'], ['policy', 'Policy', 'sliders-horizontal', 'policy.html']]],
    ['org', 'Acme', [['teams', 'Teams', 'users-round', 'teams.html'], ['members', 'Members', 'users', 'members.html'], ['devices', 'Devices and connectors', 'laptop', 'devices.html'],
      ['data', 'Data requests', 'file-lock', 'data-requests.html'], ['definitions', 'Types and playbooks', 'layers', 'definitions.html']]],
  ];
  const here = body.dataset.nav === 'work' && params.get('scope') === 'mine' ? 'mine' : body.dataset.nav;
  const readers = {lea: ['LP', 'Lea Park'], ana: ['AR', 'Ana Ruiz'], ben: ['BO', 'Ben Okafor'], tom: ['TN', 'Tom Nguyen'], omar: ['OH', 'Omar Haddad'], ida: ['IN', 'Ida Novak']};
  const [initials, readerName] = readers[params.get('as') || body.dataset.reader || 'lea'] || readers.lea;
  const inboxCount = {ben: 1, tom: 0}[params.get('as') || body.dataset.reader] ?? Number(body.dataset.inbox || 6);
  if (params.get('auth') === 'old') root.dataset.auth = 'old';
  const openGroups = JSON.parse(localStorage.getItem('baton-proto-groups') || '{"now":true,"project":true,"org":false}');
  const sideHtml = (id) => nav.map(([gid, group, items]) => {
    const open = openGroups[gid] !== false || items.some(([iid]) => iid === here);
    const list = `<ul class="nav-list" id="${id}-${gid}"${open ? '' : ' hidden'}>${items.map(([iid, label, ic, href, count]) =>
      `<li><a href="${href}"${iid === here ? ' aria-current="page"' : ''} data-tip="${label}">${icon(ic, 'i i-20')}<span class="nav-label">${label}</span>${count ? `<span class="count" aria-label="${count} waiting">${count}</span>` : ''}</a></li>`).join('')}</ul>`;
    const head = gid === 'now' ? `<h2 class="nav-head"><span class="nav-label">${group}</span></h2>`
      : `<h2><button class="nav-head" type="button" aria-expanded="${open}" aria-controls="${id}-${gid}" data-group="${gid}"><span class="nav-label" data-group-name="${gid}">${group}</span>${icon('chevron-down')}</button></h2>`;
    return `<section class="nav-group">${head}${list}</section>`;
  }).join('') + `<div class="side-foot"><button type="button" data-rail-toggle aria-pressed="false">${icon('panel-left-close', 'i i-20')}<span class="nav-label">Collapse sidebar</span></button></div>`;

  const top = document.querySelector('[data-shell-top]');
  if (top) {
    top.className = 'top';
    top.innerHTML = `
      <button class="iconbtn menu-btn" type="button" aria-label="Open the menu" aria-controls="drawer" aria-expanded="false" data-drawer>${icon('menu', 'i i-20')}</button>
      <a class="lockup" href="board.html" aria-label="firefly baton, go to the board"><img class="light" src="../../../brand/logos/firefly-baton-compact-color.svg" alt=""><img class="dark" src="../../../brand/logos/firefly-baton-compact-reversed.svg" alt=""><img class="sym light" src="../../../brand/logos/baton-symbol-color.svg" alt=""><img class="sym dark" src="../../../brand/logos/baton-symbol-reversed.svg" alt=""></a>
      <button class="switcher" type="button" aria-haspopup="true" data-switcher>${icon('folder-kanban')}<span class="name"></span>${icon('chevron-down')}</button>
      <button class="find" type="button" data-palette aria-keyshortcuts="Control+K Meta+K /">${icon('search')}<span>Search or jump to</span><kbd aria-hidden="true">${/Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl'} K</kbd></button>
      <span class="spacer"></span>
      <button class="iconbtn find-icon" type="button" data-palette aria-label="Search or jump to">${icon('search', 'i i-20')}</button>
      <span class="live" data-live="live" role="status"><span class="pulse" aria-hidden="true"></span><span data-live-text>Up to date</span></span>
      <a class="iconbtn" href="inbox.html" aria-label="Inbox, ${inboxCount ? `${inboxCount} waiting` : 'nothing waiting'}" data-tip="Inbox">${icon('inbox', 'i i-20')}${inboxCount ? `<span class="count" aria-hidden="true">${inboxCount}</span>` : ''}</a>
      <button class="avatar-btn" type="button" aria-haspopup="menu"><span class="avatar" aria-hidden="true">${initials}</span><span class="vh">Person menu, ${readerName}</span></button>`;
  }
  const side = document.querySelector('[data-shell-side]');
  if (side) {
    side.className = 'side';
    side.setAttribute('aria-label', 'Main');
    side.innerHTML = sideHtml('nav');
    const drawer = document.createElement('dialog');
    drawer.className = 'drawer';
    drawer.id = 'drawer';
    drawer.setAttribute('aria-label', 'Menu');
    drawer.innerHTML = `<div class="sheet-head"><h2>Menu</h2><button class="iconbtn" type="button" aria-label="Close the menu" data-close autofocus>${icon('x', 'i i-20')}</button></div><nav class="side" aria-label="Main">${sideHtml('drawer')}</nav>`;
    drawer.querySelector('.side-foot')?.remove();
    body.append(drawer);
    // The rail: by default from 760 to 1099 px, and wherever the reader collapsed it.
    const pref = localStorage.getItem('baton-proto-rail');
    const setRail = on => {
      side.toggleAttribute('data-rail', on);
      const b = side.querySelector('[data-rail-toggle]');
      b.setAttribute('aria-pressed', String(on));
      b.querySelector('.nav-label').textContent = on ? 'Expand sidebar' : 'Collapse sidebar';
      b.dataset.tip = on ? 'Expand sidebar' : 'Collapse sidebar';
      b.querySelector('use').setAttribute('href', on ? '#i-panel-left-open' : '#i-panel-left-close');
    };
    const tablet = matchMedia('(min-width: 760px) and (max-width: 1099px)');
    setRail(params.get('rail') === '1' || (params.get('rail') !== '0' && (pref ? pref === '1' : tablet.matches)));
    side.querySelector('[data-rail-toggle]').addEventListener('click', () => { const on = !side.hasAttribute('data-rail'); setRail(on); localStorage.setItem('baton-proto-rail', on ? '1' : '0'); });
  }
  document.addEventListener('click', e => {
    const g = e.target.closest('[data-group]');
    if (!g) return;
    const list = document.getElementById(g.getAttribute('aria-controls'));
    const open = g.getAttribute('aria-expanded') !== 'true';
    g.setAttribute('aria-expanded', String(open));
    list.hidden = !open;
    openGroups[g.dataset.group] = open;
    localStorage.setItem('baton-proto-groups', JSON.stringify(openGroups));
  });
  function nameProject(name) {
    const [title, key] = projects[projectOf(name)] || projects.payments;
    for (const b of document.querySelectorAll('.switcher')) { b.querySelector('.name').textContent = title; b.setAttribute('aria-label', `Project: ${title} (${key}). Change project`); }
    for (const el of document.querySelectorAll('[data-group-name="project"]')) el.textContent = title;
  }
  nameProject(params.get('state'));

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
    nameProject(name);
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
      // The header pill says whether the screen is current (D264); Live is only the module's name.
      const [mode, text] = root.dataset.asOf ? ['paused', 'Paused'] : (map[params.get('live')] || map[name] || ['live', 'Up to date']);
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
    const noun = body.dataset.asofNoun || 'EU fee launch';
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
    pop.className = 'pop tc-pop';
    pop.setAttribute('popover', 'auto');
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-labelledby', 'tc-title');
    const err = tc === 'future' ? `<p class="err" role="alert">${icon('circle-x')}<span>Pick a moment before now. baton cannot show what has not happened yet.</span></p>`
      : tc === 'old' ? `<p class="err" role="alert">${icon('circle-x')}<span>baton keeps 13 months, so the oldest moment it can show is Nov 21, 2025, 10:42. Pick a later moment.</span></p><p><a href="#">Show Nov 21, 2025, 10:42</a></p>` : '';
    const dateVal = tc === 'future' ? '2026-12-22' : tc === 'old' ? '2024-12-20' : '2026-12-20';
    const here = new URL(location); here.searchParams.delete('tc'); here.searchParams.delete('state'); here.searchParams.set('as_of', '2026-12-20T17:00:00+01:00');
    pop.innerHTML = `<header><div class="t"><h3 id="tc-title">Show a past moment</h3></div></header>
      <div class="row2"><label class="field">Date<input type="date" id="tc-date" value="${dateVal}" autofocus></label><label class="field">Time<input type="time" id="tc-time" value="17:00"></label></div>
      <p class="muted">Times are in your time zone, Madrid (CET).</p>
      <label class="field">Or a journal position<input type="text" inputmode="numeric" id="tc-pos" placeholder="1204330"></label>
      <div class="quick" role="group" aria-label="Quick picks"><span class="muted">Quick picks:</span><a href="#">1 hour ago</a><a href="#">Today at 00:00</a><a href="${here.pathname.split('/').pop() + here.search}">Yesterday at 17:00</a></div>
      ${err}
      ${tc === 'old' ? '' : '<p class="muted">baton keeps 13 months: from Nov 21, 2025, 10:42.</p>'}
      <footer>${asOf ? `<a class="btn" href="${nowHref()}">Back to now</a>` : ''}<a class="btn" href="${here.pathname.split('/').pop() + here.search}">Show this moment</a></footer>`;
    body.append(pop);
    for (const b of document.querySelectorAll('[popovertarget="tc-pop"]')) b.setAttribute('aria-expanded', 'false');
    pop.addEventListener('toggle', e => { for (const b of document.querySelectorAll('[popovertarget="tc-pop"]')) b.setAttribute('aria-expanded', String(e.newState === 'open')); });
    if (tc) requestAnimationFrame(() => { const opener = document.querySelector('.tc') || document.querySelector('[popovertarget="tc-pop"]'); try { pop.showPopover({source: opener}); } catch { pop.showPopover(); } });
  }

  if (states.length) showState(initial);
  if (asOf) setTimeout(() => announce(`Showing ${body.dataset.asofNoun || 'EU fee launch'} as of ${moment().label}. Actions are off.`), 0);

  // ------------------------------------------------------------ prototype bar
  // capture=1 lasts for the tab, so a journey walked by clicking links keeps the prototype bar hidden.
  if (params.get('capture') === '1') sessionStorage.setItem('baton-proto-capture', '1');
  // An automated browser (a capture or a journey walk) never shows the bar.
  if (params.get('capture') !== '1' && sessionStorage.getItem('baton-proto-capture') !== '1' && !navigator.webdriver) {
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
  // Toasts: one region, one toast at a time, 6 seconds, paused while hovered or focused. An Undo puts back what an
  // optimistic change did; the change is also visible on the page, so nothing is only in the toast.
  const toasts = document.createElement('section');
  toasts.className = 'toasts';
  toasts.setAttribute('aria-label', 'Notifications');
  body.append(toasts);
  function toast(text, opts = {}) {
    toasts.replaceChildren();
    const t = document.createElement('div');
    t.className = 'toast';
    t.innerHTML = `<span class="msg"></span>${opts.undo ? '<button class="btn undo" type="button">Undo</button>' : ''}<button class="btn icon" type="button" aria-label="Dismiss">${icon('x')}</button>`;
    t.querySelector('.msg').textContent = text;
    toasts.append(t);
    announcer.textContent = text + (opts.undo ? ' Undo available.' : '');
    lastAnnounce = Date.now();
    const close = () => { t.remove(); };
    let timer = setTimeout(close, 6000);
    const pause = () => clearTimeout(timer);
    const resume = () => { if (!t.matches(':hover, :focus-within')) timer = setTimeout(close, 6000); };
    t.addEventListener('mouseenter', pause); t.addEventListener('focusin', pause);
    t.addEventListener('mouseleave', resume); t.addEventListener('focusout', resume);
    t.querySelector('.undo')?.addEventListener('click', () => { opts.undo(); close(); toast(opts.undone || 'Undone.'); });
    t.querySelector('[aria-label="Dismiss"]').addEventListener('click', () => { close(); opts.returnFocus?.focus(); });
    return t;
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
    const select = it => { all.forEach(x => x.setAttribute('aria-selected', 'false')); it.setAttribute('aria-selected', 'true'); const d = it.dataset.sheet && document.getElementById(it.dataset.sheet); if (d) { d.returnFocusTo = it; openSheet(d); } };
    const toggle = it => { if (it.hasAttribute('aria-expanded')) it.setAttribute('aria-expanded', String(it.getAttribute('aria-expanded') !== 'true')); };
    tree.addEventListener('click', e => { const it = e.target.closest('[role="treeitem"]'); if (!it || e.target.closest('.pill, button.chip, a')) return; const twisty = e.target.closest('.twisty'); if (twisty) toggle(it); else { select(it); } focus(it); e.stopPropagation(); });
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
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); return; }
    if (e.target.closest('input, textarea, select, [contenteditable]') || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === '/') { e.preventDefault(); openPalette(); return; }
    if (pendingG) {
      pendingG = false;
      const to = {b: 'board.html', i: 'inbox.html', c: 'claims.html', w: 'work.html', t: 'trace.html'}[e.key];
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

  // ------------------------------------------------------------ command palette (Cmd/Ctrl+K, /): search and jump in one place
  // Fixture results only. It searches what the reader may see (R25.7) and offers places and actions; Enter opens the
  // selected option, arrows move, Esc closes and focus returns to where it was.
  const palData = [
    ['Go to', 'radio', [['Board', 'board.html', 'g b', 'radio'], ['Inbox', 'inbox.html', 'g i', 'inbox'], ['Work', 'work.html', 'g w', 'square-kanban'], ['Claims map', 'claims.html', 'g c', 'folder-tree'], ['Trace', 'trace.html', 'g t', 'waypoints'], ['Payments team', 'team.html', '', 'users-round']]],
    ['Work', 'list-checks', [['EU fee benchmarks · research, Ana Ruiz', 'item-research.html', 'RS-ii8vx2k4m9pq'], ['3 Fees by country · writing, Lea Park', 'item.html', 'DOC-ii8w0c3fbyxa'], ['EU fee volumes · analysis, Ben Okafor', 'work.html', 'DAT-ii8w0d9kq2re'], ['Cap EU fees in the fee engine · software, Cara Lind', 'work.html', 'F-ii8w0f5tz7mo']]],
    ['Documents and data', 'file-type', [['EU fee report.docx · Pricing library', 'claims.html', ''], ['sales.orders · acme-analytics, v13', 'claims.html', ''], ['EU fee benchmarks · corpus, 14 entries', 'claims.html', '']]],
    ['People', 'user', [['Ana Ruiz · research, Payments team', 'team.html', ''], ['Ben Okafor · data analysis, Payments team', 'team.html', ''], ['Cara Lind · software, Ledger team', 'team.html', '']]],
    ['Actions', 'square-terminal', [['Add a work item', 'work.html', ''], ['Copy: baton watch add "Pricing share" ~/Pricing', '#copy', ''], ['Connect Claude', 'devices.html', ''], ['Show a past moment', '#asof', '']]],
  ];
  let palette, palReturn;
  function buildPalette() {
    palette = document.createElement('dialog');
    palette.className = 'palette';
    palette.setAttribute('aria-label', 'Search or jump to');
    palette.setAttribute('closedby', 'any');
    palette.innerHTML = `<div class="pal-field">${icon('search', 'i i-20')}<input type="text" role="combobox" aria-expanded="true" aria-controls="pal-list" aria-autocomplete="list" aria-label="Search or jump to" placeholder="Search work, people or places" autocomplete="off"></div>
      <div class="pal-results" id="pal-list" role="listbox" aria-label="Results"></div>
      <p class="pal-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> to move</span><span><kbd>Enter</kbd> to open</span><span><kbd>Esc</kbd> to close</span></p>`;
    body.append(palette);
    const input = palette.querySelector('input');
    const list = palette.querySelector('[role="listbox"]');
    const esc = t => t.replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
    let active = 0;
    const options = () => [...list.querySelectorAll('[role="option"]')];
    const select = n => { const o = options(); if (!o.length) return; active = (n + o.length) % o.length; o.forEach((x, k) => x.setAttribute('aria-selected', String(k === active))); input.setAttribute('aria-activedescendant', o[active].id); o[active].scrollIntoView({block: 'nearest'}); };
    function render() {
      const q = input.value.trim().toLowerCase();
      const groups = palData.map(([g, ic, rows]) => [g, ic, rows.filter(r => !q || r[0].toLowerCase().includes(q) || r[2].toLowerCase().includes(q))]).filter(g => g[2].length);
      let n = 0;
      list.innerHTML = groups.length ? groups.map(([g, ic, rows]) => `<div role="group" aria-labelledby="palg-${g.replace(/\W/g, '')}"><p class="pal-group" id="palg-${g.replace(/\W/g, '')}">${g}</p>${rows.map(([label, href, hint, own]) => `<div role="option" id="palo-${n++}" data-href="${href}" aria-selected="false">${icon(own || ic)}<span class="trunc">${esc(label)}</span>${hint ? `<span class="hint">${esc(hint)}</span>` : ''}</div>`).join('')}</div>`).join('')
        : `<p class="pal-empty" role="status">Nothing you can see matches “${esc(input.value)}”. Check the spelling, or search for an id such as RS-ii8vx2k4m9pq.</p>`;
      select(0);
    }
    function go(o) {
      if (!o) return;
      const href = o.dataset.href;
      palette.close();
      if (href === '#copy') { navigator.clipboard?.writeText('baton watch add "Pricing share" ~/Pricing').catch(() => {}); toast('Copied. Run it in your terminal.'); }
      else if (href === '#asof') document.querySelector('.tc')?.click();
      else location.href = href;
    }
    input.addEventListener('input', render);
    input.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { e.preventDefault(); select(active + 1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); select(active - 1); }
      else if (e.key === 'Enter') { e.preventDefault(); go(options()[active]); }
    });
    list.addEventListener('click', e => go(e.target.closest('[role="option"]')));
    palette.addEventListener('close', () => palReturn?.focus());
    render();
  }
  function openPalette(text) {
    if (!palette) buildPalette();
    palReturn = document.activeElement;
    const input = palette.querySelector('input');
    input.value = text || '';
    input.dispatchEvent(new Event('input'));
    palette.showModal();
    input.focus();
  }
  // A sheet opened beside the content (show(), not modal) gets no Esc from the browser: close the top one here, unless a
  // modal dialog or a popover is above it, and return focus to what opened it.
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || e.defaultPrevented || document.querySelector('dialog:modal, [popover]:popover-open:not(.tip)')) return;
    const d = [...document.querySelectorAll('dialog.sheet[open]')].pop();
    if (!d) return;
    e.preventDefault(); d.close(); d.returnFocusTo?.focus();
  });
  document.addEventListener('click', e => { if (e.target.closest('[data-palette]')) openPalette(); });
  if (params.get('search') || params.get('palette')) requestAnimationFrame(() => openPalette(params.get('search') || ''));

  // ------------------------------------------------------------ tooltips: the full value of what is cut, and the
  // names of icon-only controls. Hover or focus shows it, Esc dismisses it, and the pointer can move onto it (WCAG
  // 1.4.13). The real console uses interestfor with popover="hint"; this stand-in positions one shared tip.
  const tip = document.createElement('div');
  tip.className = 'tip';
  tip.setAttribute('popover', 'manual');
  tip.setAttribute('role', 'tooltip');
  tip.id = 'tip';
  body.append(tip);
  const cut = el => el && el.scrollWidth > el.clientWidth + 1;
  function tipText(el) {
    if (el.dataset.tip && (el.closest('.side[data-rail]') || el.matches('.iconbtn, .btn.icon, [data-tip-always]'))) return el.dataset.tip;
    const truncs = [el, ...el.querySelectorAll('.trunc, .lbl, .row-link, .meta')].filter(cut);
    if (!truncs.length && el.matches('.row-link')) {
      const row = el.closest('.row-item');
      const hidden = row ? [...row.querySelectorAll('.trunc')].filter(cut) : [];
      return hidden.map(t => t.dataset.full || t.textContent.trim()).join('\n') || '';
    }
    return truncs.map(t => t.dataset.full || t.textContent.trim()).join('\n');
  }
  let tipFor = null;
  function showTip(el) {
    const text = tipText(el);
    if (!text) return;
    tip.textContent = text;
    tip.style.whiteSpace = 'pre-line';
    // Another popover may be opening in this same event; a tip that cannot open now opens on the next hover.
    if (!tip.matches(':popover-open')) { try { tip.showPopover(); } catch { return; } }
    const r = el.getBoundingClientRect(), t = tip.getBoundingClientRect();
    const inRail = el.closest('.side[data-rail]');
    let x = inRail ? r.right + 8 : r.left, y = inRail ? r.top + (r.height - t.height) / 2 : r.bottom + 4;
    if (!inRail && y + t.height > innerHeight - 8) y = r.top - t.height - 4;
    x = Math.max(8, Math.min(x, innerWidth - t.width - 8));
    tip.style.left = `${x}px`; tip.style.top = `${y}px`;
    tipFor = el;
  }
  function hideTip() { if (tip.matches(':popover-open')) { try { tip.hidePopover(); } catch {} } tipFor = null; }
  const tipTarget = e => e.target.closest?.('[data-tip], .row-link, .pill, button.chip, .trunc, .wtitle');
  // A tip shown for the focused control stays while the pointer rests elsewhere; only leaving the control hides it.
  document.addEventListener('pointerover', e => { const el = tipTarget(e); if (el && el !== tipFor) showTip(el); else if (!el && !e.target.closest('.tip') && tipFor !== document.activeElement) hideTip(); });
  document.addEventListener('focusin', e => { const el = tipTarget(e); if (el) showTip(el); else hideTip(); });
  document.addEventListener('focusout', () => hideTip());
  // The first Esc hides a tip and nothing else; the next one closes the sheet or dialog under it.
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && tipFor && tip.matches(':popover-open')) { hideTip(); e.preventDefault(); } }, true);
  // A tip stays with its control while the page scrolls (WCAG 1.4.13: it persists until hover or focus leaves).
  addEventListener('scroll', () => { if (tipFor) showTip(tipFor); }, {passive: true});

  // ------------------------------------------------------------ popovers that are dialogs get a visible Close
  for (const p of document.querySelectorAll('.pop[popover][role="dialog"]')) {
    const head = p.querySelector(':scope > header');
    if (!head || head.querySelector('.pop-close')) continue;
    head.insertAdjacentHTML('beforeend', `<button class="btn quiet icon pop-close" type="button" popovertarget="${p.id}" popovertargetaction="hide" aria-label="Close">${icon('x')}</button>`);
  }
  // ------------------------------------------------------------ popovers: keep aria-expanded true to the popover
  document.addEventListener('toggle', e => {
    const p = e.target;
    if (!(p instanceof HTMLElement) || !p.id || p === tip) return;
    for (const b of document.querySelectorAll(`[popovertarget="${p.id}"]:not([popovertargetaction="hide"])`)) b.setAttribute('aria-expanded', String(e.newState === 'open'));
    if (e.newState === 'open') hideTip();
  }, true);

  // ------------------------------------------------------------ lists: arrows move between rows, Enter opens one
  document.addEventListener('keydown', e => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
    const link = e.target.closest?.('.row-link');
    if (!link) return;
    const scope = link.closest('[data-rows]');
    if (!scope) return;
    const links = [...scope.querySelectorAll('.row-link')].filter(l => l.offsetParent);
    const i = links.indexOf(link);
    const next = {ArrowDown: links[i + 1], ArrowUp: links[i - 1], Home: links[0], End: links[links.length - 1]}[e.key];
    if (next) { e.preventDefault(); next.focus(); }
  });

  // ------------------------------------------------------------ optimistic changes with Undo
  // data-optimistic="read|hide|release" changes the row at once and offers Undo; data-fail="1" shows the refusal path:
  // the row goes back and says why, in place.
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-optimistic]');
    if (!b) return;
    const row = b.closest('.row-item, .card, .wcard');
    const kind = b.dataset.optimistic;
    const label = b.dataset.done || 'Done.';
    const apply = on => { if (kind === 'read') row.classList.toggle('is-read', on); else row.hidden = on; };
    apply(true);
    if (b.dataset.fail === '1') {
      setTimeout(() => { apply(false); const n = row.querySelector('[data-refusal]'); if (n) n.hidden = false; }, 600);
      return;
    }
    toast(label, {undo: () => apply(false), undone: b.dataset.undone || 'Put back.', returnFocus: b});
  });

  // ------------------------------------------------------------ the work board: drag, or pick up with the keyboard
  // Space or Enter picks a card up, arrows move it between columns (left and right) and lanes (up and down), Space
  // drops it, Esc puts it back. The menu "Move to…" does the same with one pointer. A move that the item's rules
  // refuse springs back and says why; a column over its WIP limit warns and never blocks (R54).
  const boards = [...document.querySelectorAll('[data-workboard]')];
  function wipOf(col) {
    const head = document.getElementById(col.dataset.head);
    if (!head) return;
    const n = document.querySelectorAll(`.wb-col[data-head="${col.dataset.head}"] .wcard:not([hidden])`).length;
    const lim = Number(head.dataset.limit || 0);
    const out = head.querySelector('.wip');
    if (!out) return;
    out.classList.toggle('over', lim > 0 && n > lim);
    out.innerHTML = lim ? `${n > lim ? icon('triangle-alert') : ''}<span>${n}<span class="vh"> cards,</span> of<span class="vh"> a limit of</span> ${lim}${n > lim ? '<span class="vh">, over the limit</span>' : ''}</span>` : `<span>${n}<span class="vh"> cards</span></span>`;
  }
  function refusal(card, col) {
    const rule = col.dataset.needs;
    if (rule === 'evidence' && card.dataset.evidence !== 'yes') return 'Done needs its evidence: record the report first.';
    if (col.dataset.lane && card.dataset.lockedBy && col.dataset.lane !== card.dataset.lane) return `${card.dataset.lockedBy} is working on it: ask for a handoff instead.`;
    return '';
  }
  // A page may ask before a move runs (a reason, a take request): window.batonBoardAsk(card, col, go) answers true when
  // it took the move over, and calls go() once the person confirms.
  function move(card, col, how, asked) {
    const why = refusal(card, col);
    const from = how === 'keyboard' && card.dataset.from ? document.querySelector(`.wb-col[data-key="${card.dataset.from}"]`) || card.parentElement : card.parentElement;
    if (!why && !asked && from !== col && window.batonBoardAsk?.(card, col, () => move(card, col, how, true))) return false;
    if (why) {
      const n = card.querySelector('.refused') || Object.assign(document.createElement('p'), {className: 'refused'});
      n.innerHTML = `${icon('circle-x')}<span>${why}</span>`;
      card.append(n);
      announce(why);
      return false;
    }
    card.querySelector('.refused')?.remove();
    col.append(card);
    card.dataset.lane = col.dataset.lane || card.dataset.lane;
    card.classList.remove('settled'); void card.offsetWidth; card.classList.add('settled');
    for (const c of new Set([from, col])) if (c.matches?.('.wb-col')) wipOf(c);
    const head = document.getElementById(col.dataset.head);
    const lim = Number(head?.dataset.limit || 0), n = document.querySelectorAll(`.wb-col[data-head="${col.dataset.head}"] .wcard:not([hidden])`).length;
    const over = lim && n > lim && from.dataset.head !== col.dataset.head ? ` ${head.querySelector('h3').textContent} is over its limit of ${lim}.` : '';
    const msg = `Moved “${card.querySelector('.wtitle').textContent}” to ${head?.querySelector('h3').textContent}${col.dataset.laneName ? `, ${col.dataset.laneName}` : ''}.${over}`;
    if (how !== 'keyboard') toast(msg, {undo: () => { from.append(card); wipOf(from); wipOf(col); }, undone: 'Moved back.'});
    else announcer.textContent = msg;
    return true;
  }
  for (const board of boards) {
    for (const col of board.querySelectorAll('.wb-col')) wipOf(col);
    let dragged = null;
    board.addEventListener('dragstart', e => { const c = e.target.closest('.wcard'); if (!c) return; dragged = c; c.classList.add('is-dragging'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', c.id); });
    board.addEventListener('dragend', () => { dragged?.classList.remove('is-dragging'); dragged = null; for (const c of board.querySelectorAll('[data-drop]')) delete c.dataset.drop; });
    board.addEventListener('dragover', e => { const col = e.target.closest('.wb-col'); if (!col || !dragged) return; e.preventDefault(); for (const c of board.querySelectorAll('[data-drop]')) if (c !== col) delete c.dataset.drop; col.dataset.drop = refusal(dragged, col) ? 'no' : 'ok'; });
    board.addEventListener('drop', e => { const col = e.target.closest('.wb-col'); if (!col || !dragged) return; e.preventDefault(); delete col.dataset.drop; move(dragged, col, 'pointer'); });
    // keyboard
    let held = null, origin = null;
    const cols = () => [...board.querySelectorAll('.wb-col')].filter(c => c.offsetParent);
    board.addEventListener('keydown', e => {
      const card = e.target.closest('.wcard');
      if (!card || e.target !== card) return;
      if (e.key === 'Enter' && !held) { const open = card.querySelector('[data-open]'); if (open) { e.preventDefault(); open.click(); } return; }
      if (e.key === ' ' && !held) { e.preventDefault(); held = card; origin = card.parentElement; card.dataset.held = ''; announcer.textContent = `Picked up “${card.querySelector('.wtitle').textContent}”. Arrows move it, Space drops it, Escape puts it back.`; return; }
      if (!held) return;
      if (e.key === 'Escape') { e.preventDefault(); origin.append(held); delete held.dataset.held; held.focus(); announcer.textContent = 'Put back.'; held = null; for (const c of cols()) wipOf(c); return; }
      if (e.key === ' ' || e.key === 'Enter') {
        e.preventDefault(); const c = held; delete held.dataset.held; held = null;
        const target = c.parentElement; origin.append(c);
        if (target !== origin) { c.dataset.from = origin.dataset.key; move(c, target, 'keyboard'); delete c.dataset.from; } else announcer.textContent = 'Dropped where it was.';
        c.focus(); for (const x of cols()) wipOf(x); return;
      }
      const all = cols(); const at = all.indexOf(held.parentElement);
      const perLane = board.querySelectorAll('.wb-heads .wb-head').length || all.length;
      const step = {ArrowRight: 1, ArrowLeft: -1, ArrowDown: perLane, ArrowUp: -perLane}[e.key];
      if (step === undefined) return;
      e.preventDefault();
      const to = all[at + step];
      if (to) { to.append(held); held.focus(); const head = document.getElementById(to.dataset.head); announcer.textContent = `${head?.querySelector('h3').textContent}${to.dataset.laneName ? `, ${to.dataset.laneName}` : ''}.${refusal(held, to) ? ' It cannot be dropped here.' : ''}`; }
    });
  }
  // Move to…: a menu in a popover lists the columns and lanes a card may go to. The popover sits outside the board.
  document.addEventListener('click', e => {
    const m = e.target.closest('[data-move-to]');
    if (!m) return;
    const card = document.getElementById(m.closest('[data-card]').dataset.card);
    const col = document.querySelector(`.wb-col[data-key="${m.dataset.moveTo}"]`);
    m.closest('[popover]')?.hidePopover();
    if (card && col) { if (col === card.parentElement) { col.prepend(card); toast(`Moved “${card.querySelector('.wtitle').textContent}” to the top.`); } else move(card, col, 'menu'); card.focus(); }
  });
  window.batonProto.refreshBoards = () => { for (const c of document.querySelectorAll('.wb-col')) wipOf(c); };

  // ------------------------------------------------------------ lanes collapse; the assignee picker filters
  document.addEventListener('click', e => {
    const h = e.target.closest('.wb-lane-head');
    if (!h) return;
    const open = h.getAttribute('aria-expanded') !== 'true';
    h.setAttribute('aria-expanded', String(open));
    document.getElementById(h.getAttribute('aria-controls')).hidden = !open;
  });
  document.addEventListener('input', e => {
    const f = e.target.closest('[data-filter-list]');
    if (!f) return;
    const q = f.value.trim().toLowerCase();
    const scope = document.getElementById(f.dataset.filterList);
    for (const o of scope.querySelectorAll('.opt-row')) o.hidden = q && !o.textContent.toLowerCase().includes(q);
    for (const g of scope.querySelectorAll('[data-pick-group]')) g.hidden = ![...g.querySelectorAll('.opt-row')].some(o => !o.hidden);
  });

  // ------------------------------------------------------------ focus on load (captures of focus states): ?focus=<CSS selector>
  if (params.get('focus')) requestAnimationFrame(() => { const el = document.querySelector(params.get('focus')); if (el) { el.focus({focusVisible: true}); } });

  // ------------------------------------------------------------ open on load (captures)
  const open = params.get('open');
  if (open) { const d = document.getElementById(open); if (d) { if (d.hasAttribute('popover')) { const src = document.querySelector(`[popovertarget="${open}"]`); requestAnimationFrame(() => { try { d.showPopover({source: src}); } catch { d.showPopover(); } }); } else { d.classList.contains('sheet') ? openSheet(d) : d.showModal(); if (params.get('stepup') === '1') showStepup(d.querySelector('form') || d); } } }
})();
