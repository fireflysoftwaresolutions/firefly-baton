import {TestBed} from '@angular/core/testing';
import type {Device, Member, Organization} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {DevicesPage} from './devices';

const organization = (connectors: boolean): Organization => ({...me().organization, surfaces: {claude_connectors: connectors, chatgpt_app: false, api_tokens: true}});
const person = (id: string, display_name: string, org_role: Member['org_role']): Member => ({id, kind: 'person', status: 'active', org_role, display_name, version: 1});
const mbp: Device = {id: 'dev_lea_mbp', member: {id: 'mbr_lea', display_name: 'Lea Park'}, kind: 'local', name: 'lea-mbp', platform: 'macos', os_version: '15', status: 'active', created_at: '2026-11-02T09:00:00Z', version: 1};

const claude: Device = {id: 'dev_claude', member: {id: 'mbr_lea', display_name: 'Lea Park'}, kind: 'connector', name: 'Claude', platform: 'connector', connector_host: 'claude.ai', status: 'active', created_at: '2026-12-20T09:00:00Z', version: 1};

async function render(role: 'admin' | 'member', connectors: boolean, devices: readonly Device[] = [mbp], connect?: string) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me(role));
  await signedIn;
  const fixture = TestBed.createComponent(DevicesPage);
  if (connect) fixture.componentRef.setInput('connect', connect);
  for (let round = 0; round < 5; round++) {
    await fixture.whenStable();
    answer('/v1/devices', {items: devices, next_cursor: null});
    answer('/v1/tokens', {items: [], next_cursor: null});
    answer('/v1/sessions', {items: [], next_cursor: null});
    answer('/v1/organization', organization(connectors));
    answer('/v1/members', {items: [person('mbr_omar', 'Omar Haddad', 'admin'), person('mbr_ana', 'Ana Ruiz', 'member'), person('mbr_lea', 'Lea Park', 'admin')], next_cursor: null});
    await new Promise((resolve) => setTimeout(resolve));
  }
  http().match(() => true).forEach((request) => request.flush({items: [], next_cursor: null}));
  await fixture.whenStable();
  return fixture.nativeElement as HTMLElement;
}

describe('DevicesPage', () => {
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
    expect(visibleText(element.querySelector('bt-banner'))).toContain('Ask Lea Park or Omar Haddad, Acme’s admins, to turn them on. Your machines keep working.');
    expect(element.querySelector('bt-banner bt-command')).toBeNull();
  });

  it('offers Connect Claude as the page’s one primary action while no connector acts for the reader', async () => {
    const element = await render('member', true);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('1 machine acts for you; no chat connector');
    expect([...element.querySelectorAll('.btn.primary')].map((button) => visibleText(button))).toEqual(['Connect Claude']);
  });

  it('leads a reader with nothing signed in to Claude, with baton login as one muted line', async () => {
    const element = await render('member', true, []);
    expect(visibleText(element.querySelector('.empty h2'))).toBe('Work with your team from Claude');
    expect(visibleText(element.querySelector('.empty .page-actions'))).toBe('See the steps');
    expect(visibleText(element.querySelector('.empty .muted'))).toBe('For coding agents on a computer, sign in from its terminal with baton login.');
    expect(element.querySelector('.empty bt-command')).toBeNull();
  });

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

  it('drops Connect Claude once a chat connector acts for the reader', async () => {
    const element = await render('member', true, [mbp, claude]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('1 machine and 1 chat connector act for you');
    expect(element.querySelector('.btn.primary')).toBeNull();
    expect(visibleText(element.querySelector('.devices-list'))).toContain('Connector, signed in through Claude');
  });
});
