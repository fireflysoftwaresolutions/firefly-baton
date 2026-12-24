import {ApplicationRef} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {page} from 'vitest/browser';
import type {Agent, Device, Member, Organization} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {provideFixedClock} from 'baton-ui';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {DevicesPage} from './devices';

const organization = (connectors: boolean): Organization => ({...me().organization, surfaces: {claude_connectors: connectors, chatgpt_app: false, api_tokens: true}});
const person = (id: string, display_name: string, org_role: Member['org_role']): Member => ({id, kind: 'person', status: 'active', org_role, display_name, version: 1});
const mbp: Device = {id: 'dev_lea_mbp', member: {id: 'mbr_lea', display_name: 'Lea Park'}, kind: 'local', name: 'lea-mbp', platform: 'macos', os_version: '15', status: 'active', created_at: '2026-11-02T09:00:00Z', version: 1};

const claude: Device = {id: 'dev_claude', member: {id: 'mbr_lea', display_name: 'Lea Park'}, kind: 'connector', name: 'Claude', platform: 'connector', connector_host: 'claude.ai', status: 'active', created_at: '2026-12-20T09:00:00Z', version: 1};
const studio: Device = {...mbp, id: 'dev_lea_studio', name: 'lea-studio', last_seen_at: '2026-12-18T15:00:00Z'};
const agentOn = (id: string, host_kind: string, label: string, on: Device): Agent => ({id, member: {id: 'mbr_lea', display_name: 'Lea Park'}, host_kind, label, device: {id: on.id, name: on.name, kind: on.kind}, capabilities: ['code', 'review'], version: 1});
const code = agentOn('agt_code', 'claude_code', 'Claude Code', mbp);
const cowork = agentOn('agt_cowork', 'claude', 'Claude Cowork', claude);

/** The page the last render made, for its route guard. */
let page$: DevicesPage;

async function render(role: 'admin' | 'member', connectors: boolean, devices: readonly Device[] = [mbp], connect?: string, scope?: 'everyone', agents: readonly Agent[] | 'fails' = [code], sessionsStatus = 200, org?: Organization | 'fails') {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me(role));
  await signedIn;
  const fixture = TestBed.createComponent(DevicesPage);
  page$ = fixture.componentInstance;
  if (connect) fixture.componentRef.setInput('connect', connect);
  if (scope) fixture.componentRef.setInput('scope', scope);
  for (let round = 0; round < 5; round++) {
    await fixture.whenStable();
    answer('/v1/devices', {items: devices, next_cursor: null});
    answer('/v1/tokens', {items: [], next_cursor: null});
    answer('/v1/sessions', sessionsStatus === 200 ? {items: [], next_cursor: null} : {type: 'unavailable', title: 'Unavailable', status: sessionsStatus}, sessionsStatus);
    if (org === 'fails') answer('/v1/organization', {type: 'unavailable', title: 'Unavailable', status: 503}, 503);
    else answer('/v1/organization', org ?? organization(connectors));
    if (agents === 'fails') answer('/v1/agents', {type: 'unavailable', title: 'Unavailable', status: 503}, 503);
    else answer('/v1/agents', {items: agents, next_cursor: null});
    answer('/v1/members', {items: [person('mbr_omar', 'Omar Haddad', 'admin'), person('mbr_ana', 'Ana Ruiz', 'member'), person('mbr_lea', 'Lea Park', 'admin')], next_cursor: null});
    await new Promise((resolve) => setTimeout(resolve));
  }
  http().match(() => true).forEach((request) => request.flush({items: [], next_cursor: null}));
  await fixture.whenStable();
  return fixture.nativeElement as HTMLElement;
}

describe('DevicesPage', () => {
  it('keeps the organization’s agents and devices for admins: a member reads why, and baton is asked nothing', async () => {
    const requests: string[] = [];
    TestBed.configureTestingModule({providers: consoleProviders()});
    const session = TestBed.inject(ConsoleSession);
    const signedIn = session.load();
    answer('/v1/me', me('member'));
    await signedIn;
    const fixture = TestBed.createComponent(DevicesPage);
    fixture.componentRef.setInput('scope', 'everyone');
    for (let round = 0; round < 3; round++) {
      await fixture.whenStable();
      for (const request of http().match(() => true)) {
        requests.push(request.request.url);
        request.flush({items: [], next_cursor: null});
      }
      await new Promise((resolve) => setTimeout(resolve));
    }
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('.empty h2'))).toBe('Only Acme admins see everyone’s agents and devices');
    expect(visibleText(element.querySelector('.empty a'))).toBe('Open My agents');
    expect(requests.filter((url) => url === '/v1/devices' || url === '/v1/sessions')).toEqual([]);
    await expectNoAxeViolations(element);
  });

  it('asks listDevices for the reader’s own devices by her member id on My agents, the only form the server accepts (D702)', async () => {
    const asked: string[] = [];
    TestBed.configureTestingModule({providers: consoleProviders()});
    const session = TestBed.inject(ConsoleSession);
    const signedIn = session.load();
    // An admin too: leaving member out would list everyone's devices on her own page.
    answer('/v1/me', me('admin'));
    await signedIn;
    const fixture = TestBed.createComponent(DevicesPage);
    await fixture.whenStable();
    for (const request of http().match(() => true)) {
      asked.push(request.request.urlWithParams);
      request.flush(request.request.url === '/v1/organization' ? organization(true) : {items: [], next_cursor: null});
    }
    await fixture.whenStable();
    expect(asked.filter((url) => url.startsWith('/v1/devices'))).toEqual(['/v1/devices?member=mbr_lea&limit=500']);
  });

  it('tells an admin how to turn Claude connectors on from a terminal, with the reason the change needs', async () => {
    const element = await render('admin', false);
    const banner = element.querySelector('bt-banner')!;
    expect(visibleText(banner)).toContain('Claude connectors are off for Acme');
    const commands = [...banner.querySelectorAll('bt-command code')].map((code) => visibleText(code));
    expect(commands).toEqual(['baton login --admin', 'baton org surface claude-connectors on --reason "Lea and Ana work from Claude"']);
    expect(element.querySelector('.page-actions .btn.primary')).toBeNull();
    await expectNoAxeViolations(element);
  });

  it('names the admins a member asks to turn Claude connectors on', async () => {
    const element = await render('member', false);
    expect(visibleText(element.querySelector('bt-banner'))).toContain('Ask Lea Park or Omar Haddad, Acme’s admins, to turn them on. Your devices keep working.');
    expect(element.querySelector('bt-banner bt-command')).toBeNull();
  });

  it('gives a member the contact Acme wrote in the Claude connectors banner when whom to ask is a contact (D568, AC-450)', async () => {
    const contact = {...organization(false), surface_contact: {setting: 'text' as const, text: 'the IT service desk.'}};
    const element = await render('member', false, [mbp], undefined, undefined, [code], 200, contact);
    const banner = element.querySelector('bt-banner')!;
    expect(visibleText(banner.querySelector('.heading'))).toBe('Claude connectors are off for Acme');
    expect(visibleText(banner.querySelector('.body'))).toBe('Acme says whom to ask: the IT service desk. Your devices keep working.');
    expect(banner.textContent).not.toContain('desk..');
    // Surfaces in Acme quotes the same sentence at the foot of the page.
    expect(visibleText(element.querySelector('bt-surfaces blockquote'))).toBe('Acme says whom to ask: the IT service desk.');
  });

  it('ends My agents with Surfaces in Acme while a surface is off, and with the agents when every surface is on (AC-448, D571)', async () => {
    const off = await render('member', true);
    const foot = off.querySelector('bt-surfaces')!;
    expect(visibleText(foot.querySelector('h2'))).toBe('Surfaces in Acme');
    expect(visibleText(foot.querySelector('blockquote'))).toBe('Ask an admin of Acme; the console lists them.');
    expect(visibleText(foot.querySelector('.admins-line'))).toBe('Acme’s admins are Lea Park and Omar Haddad.');
    // The lead says the admins switch them; no second line repeats it.
    expect(foot.querySelector('.only-admins')).toBeNull();
    // It comes after the reader's agents.
    expect(off.querySelector('.agents-by-place')!.compareDocumentPosition(foot) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    TestBed.resetTestingModule();
    const on = await render('member', true, [mbp], undefined, undefined, [code], 200, {...organization(true), surfaces: {claude_connectors: true, chatgpt_app: true, api_tokens: true}});
    expect(on.querySelector('bt-surfaces')).toBeNull();
    expect(on.querySelector('.agents-by-place')).not.toBeNull();
  });

  it('answers Stay when the reader closes the leave question with Escape, so the route stays put', async () => {
    const element = await render('admin', true, [mbp], undefined, 'everyone');
    (element.querySelector('input[name="whom-to-ask"]:not(:checked)') as HTMLInputElement).click();
    await TestBed.inject(ApplicationRef).whenStable();
    const leaving = page$.confirmLeave();
    expect(leaving).toBeInstanceOf(Promise);
    const dialog = [...element.querySelectorAll('dialog')].find((one) => one.getAttribute('aria-labelledby') === 'leave-title')!;
    expect(dialog.open).toBe(true);
    dialog.dispatchEvent(new Event('cancel', {cancelable: true}));
    dialog.close();
    // A guard left without its answer never resolves, and the test times out.
    await expect(leaving).resolves.toBe(false);
  });

  it('offers an admin Whom to ask under the organization’s device list, and says in its place when the surfaces could not load', async () => {
    const element = await render('admin', true, [mbp], undefined, 'everyone');
    const section = element.querySelector('bt-surfaces')!;
    expect(visibleText(section.querySelector('h2'))).toBe('Surfaces');
    expect(section.querySelectorAll('.choice .opt').length).toBe(3);
    expect(element.querySelector('.devices-list')!.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // The preview names the active admins the page read.
    expect(visibleText(section.querySelector('#whom-admins-explain'))).toBe('The agent names up to 3 active admins: Lea Park, Omar Haddad.');
    TestBed.resetTestingModule();
    const failed = await render('admin', true, [mbp], undefined, 'everyone', [code], 200, 'fails');
    expect(failed.querySelector('bt-surfaces')).toBeNull();
    const banner = failed.querySelector('.surfaces-failed bt-banner')!;
    expect(visibleText(banner)).toContain('baton could not load Acme’s surfaces');
    expect(visibleText(banner)).toContain('Your agents keep working.');
    expect(visibleText(banner.querySelector('button'))).toBe('Retry');
  });

  // AC-354 (in part: Live and History for an auditor): My agents offers two equal ways to connect and no primary action
  it('offers two equal choices, Connect in your chats first and Connect on a computer second, and no amber (D262)', async () => {
    const element = await render('member', true);
    expect(visibleText(element.querySelector('h1'))).toBe('My agents');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('1 agent acts for you: 1 on your computer; none is working now');
    expect([...element.querySelectorAll('.page-head .page-actions .btn')].map((button) => visibleText(button))).toEqual(['Connect in your chats', 'Connect on a computer']);
    expect(element.querySelector('.page-head .btn.primary')).toBeNull();
  });

  it('leads a reader with no agent to the chats path that needs no install, the computer last and muted, and never repeats the context as the title', async () => {
    const element = await render('member', true, [], undefined, undefined, []);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('No agent acts for you yet');
    expect([...element.querySelectorAll('.page-head .page-actions .btn')].map((button) => visibleText(button))).toEqual(['Connect in your chats', 'Connect on a computer']);
    // The one amber action of the view is the header's chats path (console.md, My agents, No agent yet).
    expect([...element.querySelectorAll('.btn.primary')].map((button) => visibleText(button))).toEqual(['Connect in your chats']);
    const empty = element.querySelector('.empty')!;
    expect(visibleText(empty.querySelector('h2'))).toBe('Work with your team from Claude');
    expect([...empty.querySelectorAll('p')].map((line) => visibleText(line))).toEqual([
      'Connect Claude so your chats and Cowork see the board and take your part of the work. Nothing to install.',
      'For coding agents on a computer, sign in from its terminal with baton login.',
    ]);
    expect(empty.querySelector('p:last-of-type')!.classList).toContain('muted');
    expect([...empty.querySelectorAll('.btn')].map((button) => visibleText(button))).toEqual(['See the steps']);
    expect(element.textContent).not.toContain('Connect Claude in your chats, or Claude Code or Codex on a computer');
    (empty.querySelector('.btn') as HTMLButtonElement).click();
    await new Promise((resolve) => setTimeout(resolve));
    expect(visibleText(element.querySelector('bt-sheet [sheet-title]'))).toBe('Connect an agent');
    await expectNoAxeViolations(element);
  });

  it('opens Connect an agent on its computer steps, with baton login and this server’s address to copy', async () => {
    const element = await render('member', true, [], 'computer');
    const sheet = element.querySelector('bt-sheet')!;
    expect(sheet.querySelector('dialog')!.open).toBe(true);
    expect(visibleText(sheet.querySelector('h2'))).toBe('Connect an agent');
    expect(sheet.querySelector<HTMLInputElement>('input[value="computer"]')?.checked).toBe(true);
    // A new computer knows no server: the command names this one, the address the console runs on.
    expect([...sheet.querySelectorAll('bt-command code')].map((code) => visibleText(code))).toEqual([`baton login --url ${location.origin}`]);
    expect(visibleText(sheet)).toContain('Open the link it prints, check that the code matches, and approve the computer.');
  });

  // AC-262 (in part: Free plan sentence, no admin step): Connect Claude gives the connector steps and the URL to copy
  it('opens the Connect Claude steps from a link, with the full tool set’s address as the other choice', async () => {
    const element = await render('member', true, [], 'claude');
    const sheet = element.querySelector('bt-sheet')!;
    expect(sheet.querySelector('dialog')!.open).toBe(true);
    expect(visibleText(sheet)).toContain('Open Customize, then Connectors, then Add custom connector.');
    const addresses = [...sheet.querySelectorAll('bt-command code')].map((code) => visibleText(code));
    expect(addresses).toEqual([`${location.origin}/mcp`, `${location.origin}/mcp/all`]);
    const all = sheet.querySelector('section[aria-labelledby="all-tools-t"]')!;
    expect(visibleText(all.querySelector('h3'))).toBe('Every tool in your chats');
    expect(visibleText(all.querySelector('p'))).toContain('To plan, add work and run playbooks from your chats too, paste this address in step 2 instead');
  });

  describe('the ChatGPT path in your chats (D784)', () => {
    const everySurfaceOn: Organization = {...organization(true), surfaces: {claude_connectors: true, chatgpt_app: true, api_tokens: true}};
    const pickApp = (sheet: Element, app: 'claude' | 'chatgpt') => (sheet.querySelector(`input[name="chat-app"][value="${app}"]`) as HTMLInputElement).click();

    it('names both chat apps on the chats card, and offers Claude first and selected under Which chat app?', async () => {
      const element = await render('member', true, [], 'chats', undefined, [code], 200, everySurfaceOn);
      const sheet = element.querySelector('bt-sheet')!;
      expect(visibleText(sheet.querySelector('input[value="chats"]')!.closest('label')!.querySelector('.explain'))).toBe('Claude or ChatGPT in your chats. Nothing to install.');
      const apps = sheet.querySelector('fieldset.apps-pick')!;
      expect(visibleText(apps.querySelector('legend'))).toBe('Which chat app?');
      expect([...apps.querySelectorAll('label')].map((label) => visibleText(label))).toEqual(['Claude', 'ChatGPT']);
      expect(apps.querySelector<HTMLInputElement>('input[value="claude"]')!.checked).toBe(true);
      expect(visibleText(sheet.querySelector('#in-claude-t'))).toBe('Connect Claude in your chats');
      // The computer path has no chat app to choose.
      (sheet.querySelector('input[value="computer"]') as HTMLInputElement).click();
      await new Promise((resolve) => setTimeout(resolve));
      expect(sheet.querySelector('fieldset.apps-pick')).toBeNull();
    });

    it('gives ChatGPT’s steps with this server’s addresses, OpenAI’s plan note and what ChatGPT receives, and no token path', async () => {
      const element = await render('member', true, [], 'chats', undefined, [code], 200, everySurfaceOn);
      const sheet = element.querySelector('bt-sheet')!;
      pickApp(sheet, 'chatgpt');
      await new Promise((resolve) => setTimeout(resolve));
      expect(visibleText(sheet.querySelector('#in-chatgpt-t'))).toBe('Connect ChatGPT in your chats');
      expect([...sheet.querySelectorAll('section[aria-labelledby="in-chatgpt-t"] .steps-ol > li')].map((step) => visibleText(step))).toEqual([
        `In ChatGPT, add a custom app with this address: ${location.origin}/mcp Copy`,
        'Sign in with your Acme account when ChatGPT opens baton’s sign-in page.',
        'In a chat, ask “what is on the baton board?” ChatGPT shows on this page within a minute of your question.',
      ]);
      expect([...sheet.querySelectorAll('bt-command code')].map((one) => visibleText(one))).toEqual([`${location.origin}/mcp`, `${location.origin}/mcp/all`]);
      const plan = sheet.querySelector('section[aria-labelledby="in-chatgpt-t"] .plan-note')!;
      expect(visibleText(plan)).toBe('OpenAI documents custom apps for ChatGPT Business, Enterprise and Edu; some Plus and Pro accounts allow them too. OpenAI’s help');
      const help = plan.querySelector('a')!;
      // A screen reader hears that the link leaves the console.
      expect(help.textContent).toBe('OpenAI’s help (opens in a new tab)');
      expect(help.getAttribute('href')).toBe('https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt');
      expect(help.getAttribute('target')).toBe('_blank');
      expect(help.getAttribute('rel')).toBe('noopener noreferrer');
      expect(visibleText(sheet.querySelector('section[aria-labelledby="all-tools-t"] p'))).toContain('paste this address in step 1 instead: ChatGPT then lists every baton tool');
      expect(visibleText(sheet.querySelector('.note'))).toContain('What ChatGPT receives');
      expect(visibleText(sheet.querySelector('.note'))).toContain('under your OpenAI account’s terms');
      expect(visibleText(sheet)).not.toContain('Use a token instead');
      expect(sheet.querySelector('#in-claude-t')).toBeNull();
      await expectNoAxeViolations(sheet as HTMLElement);
    });

    it('opens on Claude again the next time, whichever app the reader chose before', async () => {
      const element = await render('member', true, [], 'chats', undefined, [code], 200, everySurfaceOn);
      const sheet = element.querySelector('bt-sheet')!;
      pickApp(sheet, 'chatgpt');
      await new Promise((resolve) => setTimeout(resolve));
      (sheet.querySelector('[sheet-actions] .btn') as HTMLButtonElement).click();
      await new Promise((resolve) => setTimeout(resolve));
      (element.querySelector('.page-head .page-actions .btn') as HTMLButtonElement).click();
      await new Promise((resolve) => setTimeout(resolve));
      expect(sheet.querySelector<HTMLInputElement>('input[name="chat-app"][value="claude"]')!.checked).toBe(true);
      expect(sheet.querySelector('#in-claude-t')).not.toBeNull();
    });

    it('hides ChatGPT’s steps while the ChatGPT app is off, and names the admins a member asks to turn it on', async () => {
      const element = await render('member', true, [], 'chats');
      const sheet = element.querySelector('bt-sheet')!;
      pickApp(sheet, 'chatgpt');
      await new Promise((resolve) => setTimeout(resolve));
      const banner = sheet.querySelector('bt-banner')!;
      expect(visibleText(banner.querySelector('.heading'))).toBe('The ChatGPT app is off for Acme');
      expect(visibleText(banner.querySelector('.body'))).toBe('Ask Lea Park or Omar Haddad, Acme’s admins, to turn it on. Your devices keep working.');
      expect(sheet.querySelector('#in-chatgpt-t')).toBeNull();
      expect(sheet.querySelector('bt-command')).toBeNull();
    });

    it('tells an admin how to turn the ChatGPT app on from a terminal, in place of its steps', async () => {
      const element = await render('admin', true, [], 'chats');
      const sheet = element.querySelector('bt-sheet')!;
      pickApp(sheet, 'chatgpt');
      await new Promise((resolve) => setTimeout(resolve));
      const banner = sheet.querySelector('bt-banner')!;
      expect(visibleText(banner.querySelector('.heading'))).toBe('The ChatGPT app is off for Acme');
      expect([...banner.querySelectorAll('bt-command code')].map((one) => visibleText(one))).toEqual(['baton login --admin', 'baton org surface chatgpt-app on --reason "Ana and Ben work from ChatGPT too."']);
      expect(sheet.querySelector('#in-chatgpt-t')).toBeNull();
    });
  });

  it('counts chats first, and says a chat agent runs in your chats, never as a connector', async () => {
    const element = await render('member', true, [mbp, claude], undefined, undefined, [code, cowork]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 agents act for you: 1 in your chats and 1 on your computer; none is working now');
    expect([...element.querySelectorAll('.group-head')].map((head) => visibleText(head))).toEqual(['In your chats · signed in through Claude', 'lea-mbp · macOS 15']);
    expect(visibleText(element.querySelector('.devices-list'))).not.toContain('Connector');
    await expectNoAxeViolations(element);
  });

  it('lists each agent under where it runs, and keeps a computer no agent has run on as its own group, counting none (AC-433)', async () => {
    const element = await render('member', true, [studio, mbp, claude], undefined, undefined, [code, cowork]);
    const groups = [...element.querySelectorAll('.group-head')].map((head) => [visibleText(head), [...element.querySelector(`[aria-labelledby="${head.id}"]`)!.querySelectorAll('.row-item')].map((row) => visibleText(row))]);
    expect(groups).toEqual([
      ['In your chats · signed in through Claude', ['LP Claude Cowork Software and review No session yet Manage']],
      ['lea-mbp · macOS 15', ['LP Claude Code Software and review No session yet Manage']],
      ['lea-studio · macOS 15', ['No agent has run here. Your own baton commands ran here last on Dec 18. Manage']],
    ]);
    expect([...element.querySelectorAll('.agents-by-place .row-item button')].map((button) => button.textContent?.trim())).toEqual(['Manage Claude Cowork', 'Manage Claude Code', 'Manage lea-studio']);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 agents act for you: 1 in your chats and 1 on your computer; none is working now');
    await expectNoAxeViolations(element);
  });

  describe('on a phone', () => {
    afterEach(async () => page.viewport(1440, 900));

    it('labels each line of an agent’s row, Can do and then Now, as People does', async () => {
      await page.viewport(390, 844);
      const element = await render('member', true, [mbp, claude], undefined, undefined, [code, cowork]);
      const row = element.querySelector('.agents-by-place .row-item')!;
      const labels = [...row.querySelectorAll('.cell[data-label]')].map((cell) => getComputedStyle(cell, '::before').content);
      expect(labels).toEqual(['"Can do"', '"Now"']);
    });
  });

  it('lists an agent with no known place in its own group, and says when the sessions could not be read (D597)', async () => {
    // No device named yet, and no session to place it by: it is listed and counted, never hidden.
    const codex = {...agentOn('agt_codex', 'codex', 'Codex', mbp), device: undefined};
    const element = await render('member', true, [mbp], undefined, undefined, [code, codex], 503);
    const banner = element.querySelector('bt-banner')!;
    expect(visibleText(banner)).toContain('baton could not load your agents’ sessions');
    expect(visibleText(banner.querySelector('button'))).toBe('Retry');
    const groups = [...element.querySelectorAll('.group-head')].map((head) => [visibleText(head), [...element.querySelector(`[aria-labelledby="${head.id}"]`)!.querySelectorAll('.row-item')].map((row) => visibleText(row))]);
    expect(groups).toEqual([
      ['lea-mbp · macOS 15', ['LP Claude Code Software and review Not known Manage']],
      ['Place not known yet', ['LP Codex Software and review Not known']],
    ]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 agents act for you: 1 on your computer and 1 with no known place');
    await expectNoAxeViolations(element);
  });

  // AC-464: My agents never hides an agent whose place is revoked
  it('lists the agents of a reader whose computer and connector are revoked under Place not known yet, never as no agent (D616)', async () => {
    // The page lists no device of the reader's, yet baton still lists the agents that ran on them.
    const element = await render('member', true, [{...mbp, status: 'revoked'}, {...claude, status: 'revoked'}], undefined, undefined, [code, cowork]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 agents act for you: 2 with no known place; none is working now');
    const groups = [...element.querySelectorAll('.group-head')].map((head) => [visibleText(head), [...element.querySelector(`[aria-labelledby="${head.id}"]`)!.querySelectorAll('.row-item')].map((row) => visibleText(row))]);
    expect(groups).toEqual([['Place not known yet', ['LP Claude Code Software and review No session yet', 'LP Claude Cowork Software and review No session yet']]]);
    // One muted line under the heading says why and what to do, and the list it explains is described by it.
    const note = element.querySelector('.group-head + .group-note')!;
    expect(visibleText(note)).toBe('They ran on a computer or connector that was revoked or is no longer listed. Sign a computer in again with baton login, or connect Claude in your chats, and they show under it.');
    expect(element.querySelector(`[role="list"][aria-describedby="${note.id}"]`)).not.toBeNull();
    expect(element.textContent).not.toContain('No agent acts for you yet');
    expect(element.textContent).not.toContain('Work with your team from Claude');
    await expectNoAxeViolations(element);
  });

  // AC-182: Lea's connector token was issued on Dec 20 and ends on Jan 19; she opens Devices on Jan 12, then on Jan 20
  it('warns of a connector token a week before its end and says it ended after it', async () => {
    const opened = async (now: string) => {
      TestBed.resetTestingModule();
      TestBed.configureTestingModule({providers: [...consoleProviders(), provideFixedClock(new Date(now))]});
      const session = TestBed.inject(ConsoleSession);
      const signedIn = session.load();
      answer('/v1/me', me('member'));
      await signedIn;
      const fixture = TestBed.createComponent(DevicesPage);
      for (let round = 0; round < 5; round++) {
        await fixture.whenStable();
        answer('/v1/devices', {items: [mbp, claude], next_cursor: null});
        answer('/v1/tokens', {items: [{id: 'tok_claude', kind: 'connector', scopes: ['read', 'claims'], device: claude.id, created_at: '2026-12-20T09:30:00Z', expires_at: '2027-01-19T09:30:00Z'}], next_cursor: null});
        answer('/v1/sessions', {items: [], next_cursor: null});
        answer('/v1/organization', organization(true));
        answer('/v1/agents', {items: [code, cowork], next_cursor: null});
        answer('/v1/members', {items: [person('mbr_lea', 'Lea Park', 'member')], next_cursor: null});
        await new Promise((resolve) => setTimeout(resolve));
      }
      http().match(() => true).forEach((request) => request.flush({items: [], next_cursor: null}));
      await fixture.whenStable();
      return fixture.nativeElement as HTMLElement;
    };
    const chip = (element: HTMLElement) => visibleText(element.querySelector('.group-head .chip.warn'));
    const banner = (element: HTMLElement) => element.querySelector('bt-banner');

    const week = await opened('2027-01-12T10:00:00Z');
    expect(chip(week)).toBe('Token ends Jan 19');
    expect(banner(week)?.getAttribute('tone')).toBe('warning');
    expect(visibleText(banner(week))).toContain('Your connector token ends on Jan 19, in 6 days');

    const after = await opened('2027-01-20T10:00:00Z');
    expect(chip(after)).toBe('Token ended Jan 19');
    expect(banner(after)?.getAttribute('tone')).toBe('danger');
    expect(visibleText(banner(after))).toContain('Your connector token ended on Jan 19');
  });

  it('says when the agents could not be read, with Retry, and claims no empty place or agent-free page', async () => {
    const element = await render('member', true, [mbp, studio], undefined, undefined, 'fails');
    const banner = [...element.querySelectorAll('bt-banner')].find((one) => visibleText(one).includes('baton could not load your agents'))!;
    expect(visibleText(banner)).toContain('Your agents keep working. They show here once they load.');
    expect(visibleText(banner.querySelector('button'))).toBe('Retry');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('baton could not load your agents');
    // Nothing says a place has no agent, or that no agent acts for the reader.
    expect(element.querySelector('.agents-by-place')).toBeNull();
    expect(element.textContent).not.toContain('No agent has run here');
    expect(element.textContent).not.toContain('No agent acts for you yet');
    expect(element.textContent).not.toContain('Work with your team from Claude');
    await expectNoAxeViolations(element);
  });
});
