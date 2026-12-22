// The console's module shell for the prototypes: the header, and the sidebar in three zones (your own area, the place
// block, the way to the other place). Load it before ../proto.js, which then adds the states, the theme, sheets,
// dialogs, toasts and the time control. Query parameters: project=payments shows the software project, theme=,
// state=, open=, capture=1 as in ../proto.js. Fixture data only.
(() => {
  const params = new URLSearchParams(location.search);
  const body = document.body;
  const icon = (name, cls = 'i') => `<svg class="${cls}" aria-hidden="true" focusable="false"><use href="#i-${name}"/></svg>`;
  const projects = {
    'eu-fee-launch': {name: 'EU fee launch', tile: 'EU', team: 'Payments team'},
    'fee-pricing': {name: 'Fee pricing study', tile: 'FP', team: 'Payments team'},
    payments: {name: 'Payments', tile: 'PA', team: 'Payments team'},
    ledger: {name: 'Ledger', tile: 'LE', team: 'Ledger team'},
  };
  const key = projects[params.get('project')] ? params.get('project') : 'eu-fee-launch';
  const project = projects[key];
  const keep = key === 'eu-fee-launch' ? '' : `?project=${key}`;
  const place = body.dataset.place || 'project';
  const here = body.dataset.mod;
  const inbox = 6;

  // Your own area: what waits for you, what you are responsible for, and the agents that act for you.
  const mine = [
    ['inbox', 'Inbox', 'inbox', 'inbox.html', inbox],
    ['mine', 'My work', 'list-checks', 'my-work.html'],
    ['agents', 'My agents', 'bot', 'agents.html'],
  ];
  // The project's five modules, always the same five in the same order.
  const modules = [
    ['overview', 'Overview', 'house', 'overview.html'],
    ['work', 'Work', 'square-kanban', 'work.html'],
    ['live', 'Live', 'radio', 'live.html'],
    ['history', 'History', 'history', 'history.html'],
    ['settings', 'Settings', 'settings', 'settings.html'],
  ];
  // The organization's pages, for everyone to read and for admins to change.
  const org = [
    ['people', 'People', 'users', 'org.html'],
    ['teams', 'Teams', 'users-round', '#'],
    ['devices', 'Agents and devices', 'laptop', '#'],
    ['types', 'Work types', 'layers', '#'],
    ['data', 'Data requests', 'file-lock', '#'],
  ];
  const link = ([id, label, ic, href, count]) => {
    const h = place === 'project' && !href.includes('?') ? href + keep : href;
    return `<li><a href="${h}"${id === here ? ' aria-current="page"' : ''}>${icon(ic, 'i i-20')}<span class="nav-label">${label}</span>${count ? `<span class="count" aria-label="${count} waiting">${count}</span>` : ''}</a></li>`;
  };
  const block = place === 'org'
    ? `<section class="place" aria-label="Acme organization">
        <button class="place-switch" type="button" popovertarget="place-pop" aria-label="Acme organization. Change where you work">
          <span class="place-tile org" aria-hidden="true">${icon('building-2')}</span><span class="t"><span class="name">Acme</span><span class="sub">Organization, 9 people</span></span>${icon('chevron-down')}</button>
        <ul class="nav-list">${org.map(link).join('')}</ul></section>`
    : `<section class="place" aria-label="Project ${project.name}">
        <button class="place-switch" type="button" popovertarget="place-pop" aria-label="Project ${project.name}, ${project.team}. Change project">
          <span class="place-tile" aria-hidden="true">${project.tile}</span><span class="t"><span class="name">${project.name}</span><span class="sub">${project.team}</span></span>${icon('chevron-down')}</button>
        <ul class="nav-list">${modules.map(link).join('')}</ul></section>`;
  const foot = place === 'org'
    ? `<a href="overview.html">${icon('arrow-left', 'i i-20')}<span class="nav-label">Back to EU fee launch</span></a>`
    : `<a href="org.html">${icon('building-2', 'i i-20')}<span class="nav-label">Acme</span><span class="sub">Organization</span></a>`;
  const sideHtml = `
    <section class="me" aria-label="You">
      <p class="me-who"><span class="avatar" aria-hidden="true">LP</span><span class="nav-label">Lea Park</span></p>
      <ul class="nav-list">${mine.map(link).join('')}</ul>
    </section>
    ${block}
    <div class="side-foot">${foot}</div>`;

  const top = document.querySelector('[data-mod-top]');
  if (top) {
    top.className = 'top';
    top.innerHTML = `
      <button class="iconbtn menu-btn" type="button" aria-label="Open the menu" aria-controls="drawer" aria-expanded="false" data-drawer>${icon('menu', 'i i-20')}</button>
      <a class="lockup" href="inbox.html" aria-label="firefly baton, go to your inbox"><img class="light" src="../../../../brand/logos/firefly-baton-compact-color.svg" alt=""><img class="dark" src="../../../../brand/logos/firefly-baton-compact-reversed.svg" alt=""><img class="sym light" src="../../../../brand/logos/baton-symbol-color.svg" alt=""><img class="sym dark" src="../../../../brand/logos/baton-symbol-reversed.svg" alt=""></a>
      <button class="find" type="button" data-palette>${icon('search')}<span>Search or jump to</span><kbd aria-hidden="true">⌘ K</kbd></button>
      <span class="spacer"></span>
      <button class="iconbtn find-icon" type="button" data-palette aria-label="Search or jump to">${icon('search', 'i i-20')}</button>
      <span class="live" data-live="live" role="status"><span class="pulse" aria-hidden="true"></span><span data-live-text>Live</span></span>
      <a class="iconbtn" href="inbox.html" aria-label="Inbox, ${inbox} waiting">${icon('inbox', 'i i-20')}<span class="count" aria-hidden="true">${inbox}</span></a>
      <button class="avatar-btn" type="button" aria-haspopup="menu" popovertarget="me-pop"><span class="avatar" aria-hidden="true">LP</span><span class="vh">Person menu, Lea Park</span></button>`;
  }
  const side = document.querySelector('[data-mod-side]');
  if (side) {
    side.className = 'side mod';
    side.setAttribute('aria-label', 'Main');
    side.innerHTML = sideHtml;
    const drawer = document.createElement('dialog');
    drawer.className = 'drawer';
    drawer.id = 'drawer';
    drawer.setAttribute('aria-label', 'Menu');
    drawer.innerHTML = `<div class="sheet-head"><h2>Menu</h2><button class="iconbtn" type="button" aria-label="Close the menu" data-close autofocus>${icon('x', 'i i-20')}</button></div><nav class="side mod" aria-label="Main">${sideHtml}</nav>`;
    body.append(drawer);
  }

  // The place menu: the reader's projects first, then All projects (for Live, Work and History across Acme), then the
  // organization. Choosing one keeps the module when the new place has it.
  const pop = document.createElement('div');
  pop.id = 'place-pop';
  pop.className = 'pop place-pop';
  pop.setAttribute('popover', 'auto');
  pop.setAttribute('role', 'dialog');
  pop.setAttribute('aria-label', 'Change where you work');
  const mod = place === 'project' ? (modules.find(m => m[0] === here) || modules[0])[3] : 'overview.html';
  const pick = (k, sub) => `<a href="${mod}${k === 'eu-fee-launch' ? '' : `?project=${k}`}"${place === 'project' && k === key ? ' aria-current="true"' : ''}><span class="place-tile" aria-hidden="true">${projects[k].tile}</span><span class="t"><b>${projects[k].name}</b><span class="sub">${sub}</span></span></a>`;
  pop.innerHTML = `<label class="field"><span class="vh">Find a project</span><input type="search" placeholder="Find a project"></label>
    <p class="grp">Your projects</p>
    ${pick('eu-fee-launch', 'Payments team, active')}${pick('fee-pricing', 'Payments team, active')}${pick('payments', 'Payments team, active')}
    <p class="grp">Other projects you can see</p>
    ${pick('ledger', 'Ledger team, active')}
    <hr>
    <a href="live.html"><span class="place-tile" aria-hidden="true">${icon('layers')}</span><span class="t"><b>All projects</b><span class="sub">Live, Work and History across Acme</span></span></a>
    <a href="org.html"${place === 'org' ? ' aria-current="true"' : ''}><span class="place-tile org" aria-hidden="true">${icon('building-2')}</span><span class="t"><b>Acme organization</b><span class="sub">People, teams, agents, work types</span></span></a>`;
  body.append(pop);

  // The person menu keeps what is about the reader but is not daily work: their data, the theme, the shortcuts.
  const me = document.createElement('div');
  me.id = 'me-pop';
  me.className = 'pop menu';
  me.setAttribute('popover', 'auto');
  me.innerHTML = `<p><b>Lea Park</b><br><span class="muted">Lead of the Payments team, Acme admin</span></p>
    <a href="#">${icon('file-lock')}Your data</a><a href="#">${icon('sun-moon')}Theme: System</a><a href="#">${icon('keyboard')}Keyboard shortcuts</a><a href="#">${icon('log-out')}Sign out</a>`;
  body.append(me);
})();
