import {TestBed} from '@angular/core/testing';
import {page} from 'vitest/browser';
import type {Agent, Device, Member, Team} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {MembersPage} from './members';

const person = (id: string, display_name: string, org_role: Member['org_role']): Member => ({id, kind: 'person', status: 'active', org_role, display_name, version: 1});

/** Every request the page made after the members list, with its query, in order. */
let asked: string[] = [];

/** Renders People for Lea Park in `role`; `reads` answers chosen list reads by path, the others answer no items. */
async function render(role: 'admin' | 'auditor' | 'member', teams: Team[] = [], more: Member[] = [], placeholder?: string, reads: Record<string, readonly unknown[]> = {}, filter?: string) {
  asked = [];
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me(role));
  await signedIn;
  const fixture = TestBed.createComponent(MembersPage);
  if (placeholder) fixture.componentRef.setInput('placeholder', placeholder);
  if (filter) fixture.componentRef.setInput('role', filter);
  for (let round = 0; round < 4; round++) {
    await fixture.whenStable();
    answer('/v1/members', {items: [person('mbr_lea', 'Lea Park', 'admin'), person('mbr_ana', 'Ana Ruiz', 'member'), ...more], next_cursor: null});
    http()
      .match(() => true)
      .forEach((request) => {
        asked.push(request.request.urlWithParams);
        const url = request.request.url;
        if (url.endsWith(':merge-preview')) request.flush({counts: {imported_records: 1204, items: 312, plans: 4, lessons: 2400, comments: 88}});
        else request.flush({items: url === '/v1/teams' ? teams : (reads[url] ?? []), next_cursor: null});
      });
    await new Promise((resolve) => setTimeout(resolve));
  }
  await fixture.whenStable();
  return fixture.nativeElement as HTMLElement;
}

describe('MembersPage', () => {
  it('gives an admin no Invite button but the commands that invite people from a terminal, under the list', async () => {
    const element = await render('admin');
    expect(element.querySelector('.page-actions .btn.primary')).toBeNull();
    expect([...element.querySelectorAll('button')].map((button) => visibleText(button))).not.toContain('Invite people');
    const how = element.querySelector('.invite-how')!;
    expect(element.querySelector('.org-members')!.compareDocumentPosition(how) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(visibleText(how.querySelector('p'))).toBe(
      'Invite people from a terminal: get admin rights for an hour, then invite each person by email. They join when they sign in to baton with that address, before the invitation expires.',
    );
    expect([...how.querySelectorAll('bt-command code')].map((code) => visibleText(code))).toEqual(['baton login --admin', 'baton invite add <email>']);
    expect(visibleText(how.querySelector('.hint'))).toBe('baton invite ls shows who is invited; baton invite revoke <email> withdraws one.');
    await expectNoAxeViolations(element);
  });

  it('opens on the list of people: an import’s placeholder is a row of it, with Merge…, and no banner above the list', async () => {
    const placeholder: Member = {id: 'mbr_ph', kind: 'placeholder', status: 'active', org_role: 'member', display_name: 'ana@old-mac', placeholder_identity: 'ana@old-mac', created_at: '2026-12-21T09:00:00Z', version: 1} as Member;
    const element = await render('admin', [], [placeholder]);
    expect(element.querySelector('bt-banner')).toBeNull();
    expect(visibleText(element.querySelector('header .context') as HTMLElement)).toBe('2 people in Acme');
    const row = [...element.querySelectorAll('.org-members .row-item')].find((one) => one.textContent?.includes('ana@old-mac')) as HTMLElement;
    expect(visibleText(row)).toContain('From the devkit import, Dec 21');
    expect(visibleText(row)).toContain('1,204 imported records');
    expect([...row.querySelectorAll('button')].map((button) => visibleText(button))).toContain('Merge…');
  });

  it('opens on the placeholder the inbox asks about: its row selected, in view, with focus on Merge…', async () => {
    const placeholder: Member = {id: 'mbr_ph', kind: 'placeholder', status: 'active', org_role: 'member', display_name: 'ana@old-mac', placeholder_identity: 'ana@old-mac', created_at: '2026-12-21T09:00:00Z', version: 1} as Member;
    const element = await render('admin', [], [placeholder], 'mbr_ph');
    // Focus moves once the row is rendered and scrolled into view: wait for that, not for a fixed time.
    await vi.waitFor(() => expect(document.activeElement?.textContent?.trim()).toBe('Merge… ana@old-mac'));
    const row = element.querySelector('#placeholder-mbr_ph') as HTMLElement;
    expect(row.classList).toContain('is-selected');
  });

  describe('on a phone', () => {
    afterEach(async () => page.viewport(1440, 900));

    it('ends every role at one edge, with Merge… and More on their own line', async () => {
      await page.viewport(390, 844);
      const placeholder: Member = {id: 'mbr_ph', kind: 'placeholder', status: 'active', org_role: 'member', display_name: 'ana@old-mac', placeholder_identity: 'ana@old-mac', created_at: '2026-12-21T09:00:00Z', version: 1} as Member;
      const element = await render('admin', [], [person('mbr_ben', 'Ben Okafor', 'member'), placeholder]);
      const roles = [...element.querySelectorAll('.org-members .row-item [data-label="Role"] .trunc')] as HTMLElement[];
      expect(roles.length).toBe(4);
      expect(new Set(roles.map((role) => Math.round(role.getBoundingClientRect().right))).size).toBe(1);
      const merge = [...element.querySelectorAll('.org-members .row-item button')].find((button) => button.textContent?.includes('Merge…')) as HTMLElement;
      const role = roles.at(-1)!;
      expect(merge.getBoundingClientRect().top).toBeGreaterThan(role.getBoundingClientRect().bottom);
      // More stays on the first line, after the role.
      const ana = [...element.querySelectorAll('.org-members .row-item')].find((one) => one.textContent?.includes('Ana Ruiz')) as HTMLElement;
      const more = ana.querySelector('button[aria-label="More for Ana Ruiz"]') as HTMLElement;
      const anaRole = ana.querySelector('[data-label="Role"] .trunc') as HTMLElement;
      expect(more.getBoundingClientRect().left).toBeGreaterThanOrEqual(anaRole.getBoundingClientRect().right);
      expect(more.getBoundingClientRect().top).toBeLessThan(anaRole.getBoundingClientRect().bottom);
    });
  });

  it('shows an away person’s return on the tag and each person’s email as a line under the name, none of it in a tip', async () => {
    const ben = {...person('mbr_ben', 'Ben Okafor', 'member'), email: 'ben.okafor@acme.example', availability: {away: true, until: '2027-01-06'}} as Member;
    const element = await render('admin', [], [ben]);
    const row = [...element.querySelectorAll('.org-members .row-item')].find((one) => one.querySelector('.cell bdi')?.textContent === 'Ben Okafor')!;
    const away = row.querySelector('.away-tag') as HTMLElement;
    expect(visibleText(away)).toBe('Away until Jan 6');
    expect(away.hasAttribute('data-tip')).toBe(false);
    expect(visibleText(row.querySelector('.email'))).toBe('ben.okafor@acme.example');
    expect(row.querySelector('.cell:first-child [data-tip]')).toBeNull();
    await expectNoAxeViolations(element);
  });

  it('names each person in plain text and links each of their teams to its page', async () => {
    const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
    const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
    const element = await render('member', [
      {id: 'team_payments', name: 'Payments', archived: false, version: 1, members: [{member: lea, role: 'lead'}, {member: ana, role: 'member'}]},
      {id: 'team_ledger', name: 'Ledger', archived: false, version: 1, members: [{member: ana, role: 'member'}]},
    ] as Team[]);
    const rowOf = (name: string) => [...element.querySelectorAll('.org-members .row-item')].find((one) => one.querySelector('.cell bdi')?.textContent === name)!;
    const row = rowOf('Ana Ruiz');
    // A name that opened the person's first team said one thing and did another; the teams are the links.
    expect([...row.querySelectorAll('.cell:first-child a')]).toEqual([]);
    const teams = row.querySelector('[data-label="Teams"]')!;
    expect([...teams.querySelectorAll('a')].map((link) => [visibleText(link), link.getAttribute('href')])).toEqual([
      ['Payments', '/org/teams/team_payments'],
      ['Ledger', '/org/teams/team_ledger'],
    ]);
    const leaTeams = rowOf('Lea Park').querySelector('[data-label="Teams"]')!;
    expect(visibleText(leaTeams)).toBe('Payments, lead');
    await expectNoAxeViolations(element);
  });

  it('shows a member who is not an admin her own team’s people only, read-only, with no action column', async () => {
    const payments = {id: 'team_payments', name: 'Payments', archived: false, version: 1, members: ['mbr_lea', 'mbr_ana', 'mbr_ben', 'mbr_tom'].map((id) => ({member: {id, display_name: id}, role: 'member' as const}))} as Team;
    const ledger = {id: 'team_ledger', name: 'Ledger', archived: false, version: 1, members: [{member: {id: 'mbr_cara', display_name: 'Cara Lind'}, role: 'lead' as const}]} as Team;
    const element = await render('member', [payments, ledger], [person('mbr_ben', 'Ben Okafor', 'member'), person('mbr_tom', 'Tom Nguyen', 'member'), person('mbr_cara', 'Cara Lind', 'member')]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('4 of Acme’s 5 people: your team, Payments. Admins see everyone.');
    const names = [...element.querySelectorAll('.org-members .row-item .cell:first-child')].map((cell) => visibleText(cell));
    expect(names.map((name) => name.replace(/^[A-Z]{2} /, ''))).toEqual(['Ana Ruiz', 'Ben Okafor', 'Lea Park (you)', 'Tom Nguyen']);
    expect(element.querySelector('.org-members.with-actions')).toBeNull();
    expect(element.querySelectorAll('.org-members .row-item .cell.end')).toHaveLength(0);
    expect(element.querySelector('.org-members .row-head')!.children).toHaveLength(5);
  });

  it('lists only the admins when the link asks for them (?role=admin), and offers everyone back', async () => {
    const element = await render('admin', [], [person('mbr_omar', 'Omar Haddad', 'admin'), person('mbr_ben', 'Ben Okafor', 'member')], undefined, {}, 'admin');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 admins in Acme');
    const names = [...element.querySelectorAll('.org-members .row-item .cell:first-child')].map((cell) => visibleText(cell).replace(/^[A-Z]{2} /, ''));
    expect(names).toEqual(['Lea Park (you)', 'Omar Haddad']);
    const back = [...element.querySelectorAll('a')].find((link) => visibleText(link) === 'Show everyone') as HTMLAnchorElement;
    expect(back.getAttribute('href')).toBe('/org/people');
  });

  it('shows a member who is not an admin no way to invite', async () => {
    const element = await render('member');
    expect(element.querySelector('.org-members')).not.toBeNull();
    expect(element.querySelector('.invite-how')).toBeNull();
    expect(element.querySelector('.page-actions .btn.primary')).toBeNull();
  });

  describe('devices and agents', () => {
    const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
    const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
    const machine = (id: string, owner: typeof lea): Device => ({id, member: owner, kind: 'local', name: id, platform: 'macos', status: 'active', created_at: '2026-11-02T09:00:00Z', version: 1});
    // Lea and Ana share the Payments team, so a member sees Ana's row, with her devices and agents unseen.
    const sharedTeam = {id: 'team_payments', name: 'Payments', archived: false, version: 1, members: [{member: lea, role: 'lead'}, {member: ana, role: 'member'}]} as Team;
    const agentOf = (id: string, owner: typeof lea, on: Device): Agent => ({id, member: owner, host_kind: 'claude-code', label: 'Claude Code', device: {id: on.id, name: on.name, kind: on.kind}, capabilities: [], version: 1});
    const leaMbp = machine('lea-mbp', lea);
    const anaMbp = machine('ana-mbp', ana);
    const cellsOf = (element: HTMLElement, name: string) => {
      const row = [...element.querySelectorAll('.org-members .row-item')].find((one) => one.querySelector('.cell bdi')?.textContent === name)!;
      return [visibleText(row.querySelector('[data-label="Devices and agents"]')), visibleText(row.querySelector('[data-label="Working now"]'))];
    };

    it('asks listDevices for a member’s own devices by her member id, the only form the server accepts (D702)', async () => {
      await render('member');
      expect(asked.filter((url) => url.startsWith('/v1/devices'))).toEqual(['/v1/devices?member=mbr_lea&limit=500']);
    });

    it('leaves another person’s devices and agents and working now empty for a member, who is given only her own (D703)', async () => {
      // As the server answers a member: her own devices and agents, nobody else's.
      const element = await render('member', [sharedTeam], [], undefined, {'/v1/devices': [leaMbp], '/v1/agents': [agentOf('agt_lea', lea, leaMbp)]});
      expect(cellsOf(element, 'Lea Park')).toEqual(['1 device, 1 agent', 'none']);
      expect(cellsOf(element, 'Ana Ruiz')).toEqual(['', '']);
      await expectNoAxeViolations(element);
    });

    it('counts everyone’s devices and agents for an auditor, who lists the whole organization’s (D703)', async () => {
      const element = await render('auditor', [], [], undefined, {'/v1/devices': [leaMbp, anaMbp], '/v1/agents': [agentOf('agt_lea', lea, leaMbp), agentOf('agt_ana', ana, anaMbp)]});
      expect(asked.filter((url) => url.startsWith('/v1/devices'))).toEqual(['/v1/devices?limit=500']);
      expect(cellsOf(element, 'Ana Ruiz')).toEqual(['1 device, 1 agent', 'none']);
    });

    it('shows no label without a value on a phone: another person’s empty cells are left out for a member', async () => {
      await page.viewport(390, 844);
      try {
        const element = await render('member', [sharedTeam], [], undefined, {'/v1/devices': [leaMbp], '/v1/agents': [agentOf('agt_lea', lea, leaMbp)]});
        const shown = (name: string) => {
          const row = [...element.querySelectorAll('.org-members .row-item')].find((one) => one.querySelector('.cell bdi')?.textContent === name)!;
          return [...row.querySelectorAll<HTMLElement>('.cell[data-label]')].filter((cell) => cell.checkVisibility()).map((cell) => cell.dataset['label']);
        };
        expect(shown('Lea Park')).toEqual(['Role', 'Teams', 'Devices and agents', 'Working now']);
        expect(shown('Ana Ruiz')).toEqual(['Role', 'Teams']);
      } finally {
        await page.viewport(1440, 900);
      }
    });
  });
});
