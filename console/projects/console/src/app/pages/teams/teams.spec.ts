import {TestBed} from '@angular/core/testing';
import {page} from 'vitest/browser';
import {Tips, type TeamView} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, project} from '../../../testing/console-testing';
import {Projects} from '../../core/projects';
import {TeamPage} from './team';
import {TeamsPage} from './teams';
import {availabilityWords, canDo, loadWords, teamContext} from './teams-model';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const raj = {id: 'mbr_raj', display_name: 'Raj Mehta'};
const view: TeamView = {
  team: {id: 'team_payments', name: 'Payments'},
  rows: [
    {member: raj, role: 'member', capabilities: ['software', 'review'], agents: [], availability: {away: true, until: '2027-01-06', next: null}, load: {open: 6, capacity: 5}, now: {items_in_progress: [], steps_running: [], claims_held: 0}},
    {
      member: lea,
      role: 'lead',
      capabilities: ['writing', 'review'],
      agents: [
        {agent: {id: 'agt_lea_cowork', member: lea, host_kind: 'mcp:claude-ai', label: 'Claude Cowork', device: {id: 'dev_claude_lea', name: 'Claude', kind: 'connector'}, version: 1}, live_sessions: [{id: 'ses_1', host_kind: 'mcp:claude-ai', started_at: '2026-12-21T09:00:00Z', state: 'active'}]},
        {agent: {id: 'agt_lea_code', member: lea, host_kind: 'claude-code', label: 'Claude Code', device: {id: 'dev_lea_mbp', name: 'lea-mbp', kind: 'local'}, capabilities: ['code', 'review'], surfaces: ['Claude Code', 'Claude Code on the web'], version: 1}, live_sessions: []},
      ],
      availability: null,
      load: {open: 4, capacity: 5},
      now: {items_in_progress: [], steps_running: [], claims_held: 0},
    },
  ],
};

async function withProjects(more: ReturnType<typeof project>[] = []) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch', {team: {id: 'team_payments', name: 'Payments'}}), project('acme/ledger', 'Ledger', {team: {id: 'team_ledger', name: 'Ledger'}}), ...more], next_cursor: null});
  await loading;
}

describe('team words', () => {
  it('says what a person can do, their room and when they are away, never as a ranking', () => {
    expect(canDo(['data', 'software', 'review'])).toBe('Data analysis, software and review');
    expect(canDo(['code', 'review'])).toBe('Code and review');
    expect(canDo([])).toBe('Nothing listed yet');
    expect(loadWords({open: 6, capacity: 5})).toEqual({text: '6 of 5 open', over: true});
    expect(availabilityWords({away: true, until: '2027-01-06', next: null})).toEqual({text: 'Away until Jan 6', away: true});
    expect(availabilityWords(null)).toEqual({text: 'Here', away: false});
    const owned = [project('acme/eu-fee-launch', 'EU fee launch', {team: {id: 'team_payments', name: 'Payments'}}), project('acme/payments', 'Payments', {team: {id: 'team_payments', name: 'Payments'}})];
    // The members' agents in the team's projects, each once (R46.9, D530), and the projects are part of the count.
    expect(teamContext(view, owned)).toBe('Led by Lea Park; 2 people and 2 agents in its 2 projects');
    const quiet: TeamView = {team: {id: 'team_ledger', name: 'Ledger'}, rows: view.rows.map((row) => ({...row, role: row.member.id === 'mbr_lea' ? 'lead' : 'member', agents: []}))};
    expect(teamContext(quiet, [project('acme/ledger', 'Ledger', {team: {id: 'team_ledger', name: 'Ledger'}})])).toBe('Led by Lea Park; 2 people and no agents in its projects');
  });
});

describe('TeamsPage', () => {
  it('lists the teams with their lead, people and the projects they own', async () => {
    await withProjects();
    const fixture = TestBed.createComponent(TeamsPage);
    http()
      .expectOne((request) => request.url === '/v1/teams')
      .flush({items: [{id: 'team_payments', name: 'Payments', archived: false, version: 1, members: [{member: lea, role: 'lead'}, {member: raj, role: 'member'}]}], next_cursor: null});
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('1 team in your organization; every project belongs to one');
    expect([...element.querySelectorAll('.row-item .cell')].map((cell) => visibleText(cell))).toEqual(['PA Payments', 'Lea Park', '2 people', '1', 'EU fee launch']);
    expect(element.querySelector('a.row-link')?.getAttribute('href')).toBe('/org/teams/team_payments');
    await expectNoAxeViolations(element);
  });
});

describe('TeamPage', () => {
  it('lists people in name order with their agents, what they can do, their room and availability', async () => {
    await withProjects();
    const fixture = TestBed.createComponent(TeamPage);
    fixture.componentRef.setInput('team', 'team_payments');
    await fixture.whenStable();
    http().expectOne((request) => request.url === '/v1/reports/team' && request.params.get('team') === 'team_payments').flush(view);
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('h1'))).toBe('Payments team');
    const rows = [...element.querySelectorAll('.team-list .row-item')];
    expect(rows.map((row) => visibleText(row.querySelector('.row-link')))).toEqual(['Lea Park', 'Raj Mehta']);
    // Each agent by its own label and where it runs, as My agents and People name it (AC-434).
    expect(visibleText(rows[0].querySelector('[data-label=Agents]'))).toBe('LP Claude Cowork and Claude Code on lea-mbp');
    expect(visibleText(rows[1].querySelector('[data-label=Agents]'))).toBe('No agent in these projects');
    expect(visibleText(rows[1].querySelector('.capacity'))).toBe('6 of 5 open');
    expect(rows[1].querySelector('.capacity')?.classList).toContain('over');
    expect(visibleText(rows[1].querySelector('[data-label=Availability]'))).toBe('Away until Jan 6');
    rows[0].querySelector<HTMLButtonElement>('.row-link')!.click();
    await fixture.whenStable();
    const sheet = element.querySelector('dialog.sheet') as HTMLDialogElement;
    expect(sheet.open).toBe(true);
    expect(visibleText(sheet.querySelector('h2'))).toBe('Lea Park');
    expect(visibleText(sheet.querySelector('#pa-t'))).toBe('Their agents in the team’s projects');
    // What each agent can do, in the words agents use, and where it runs (AC-246, R46.4).
    expect([...sheet.querySelectorAll('.agent-row .t')].map((one) => visibleText(one))).toEqual(['Claude Cowork Working now', 'Claude Code on lea-mbp No live session Can do code and review · runs on Claude Code and Claude Code on the web']);
    await expectNoAxeViolations(element);
  });

  it('lists no agent for a person working in the console or a terminal herself, and counts none (host_kind direct, D726)', async () => {
    await withProjects();
    const fixture = TestBed.createComponent(TeamPage);
    fixture.componentRef.setInput('team', 'team_payments');
    await fixture.whenStable();
    const direct = {agent: {id: 'agt_lea_direct', member: lea, host_kind: 'direct', label: '', device: null, version: 1}, live_sessions: [{id: 'ses_lea_console', host_kind: 'direct', started_at: '2026-12-21T09:00:00Z', state: 'active' as const}]};
    const withDirect: TeamView = {...view, rows: view.rows.map((row) => (row.member.id === 'mbr_lea' ? {...row, agents: [...row.agents, direct]} : row))};
    http().expectOne((request) => request.url === '/v1/reports/team').flush(withDirect);
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('header .context'))).toBe('Led by Lea Park; 2 people and 2 agents in its project');
    const leaRow = [...element.querySelectorAll('.team-list .row-item')].find((row) => visibleText(row.querySelector('.row-link')) === 'Lea Park')!;
    expect(visibleText(leaRow.querySelector('[data-label=Agents]'))).toBe('LP Claude Cowork and Claude Code on lea-mbp');
  });

  describe('on a phone', () => {
    afterEach(async () => page.viewport(1440, 900));

    it('wraps what a person can do, as it wraps their agents, so each value shows whole where nothing hovers', async () => {
      await page.viewport(390, 844);
      await withProjects();
      const fixture = TestBed.createComponent(TeamPage);
      fixture.componentRef.setInput('team', 'team_payments');
      await fixture.whenStable();
      const wide = {...view, rows: view.rows.map((row) => (row.member.id === 'mbr_raj' ? {...row, capabilities: ['data', 'software', 'review', 'research', 'writing']} : row))};
      http().expectOne((request) => request.url === '/v1/reports/team').flush(wide);
      await new Promise((resolve) => setTimeout(resolve));
      await fixture.whenStable();
      const value = (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.team-list .row-item [data-label="Can do"] > .trunc')[1];
      expect(value.scrollWidth).toBeLessThanOrEqual(value.clientWidth);
      expect(value.getBoundingClientRect().height).toBeGreaterThan(30);
    });

    it('labels Agents and Open in each row with a term the keyboard and a tap reach, described by the column’s words', async () => {
      await page.viewport(390, 844);
      await withProjects();
      const fixture = TestBed.createComponent(TeamPage);
      fixture.componentRef.setInput('team', 'team_payments');
      await fixture.whenStable();
      http().expectOne((request) => request.url === '/v1/reports/team').flush(view);
      await new Promise((resolve) => setTimeout(resolve));
      await fixture.whenStable();
      const row = (fixture.nativeElement as HTMLElement).querySelector('.team-list .row-item')!;
      const cells = ['Agents', 'Open'].map((label) => row.querySelector<HTMLElement>(`[data-label="${label}"]`)!);
      const terms = cells.map((cell) => cell.querySelector<HTMLButtonElement>('bt-term button'));
      expect(terms.map((term) => (term ? visibleText(term) : null))).toEqual(['Agents', 'Open']);
      expect(cells.map((cell) => [getComputedStyle(cell, '::before').content, cell.hasAttribute('data-tip')])).toEqual([
        ['none', false],
        ['none', false],
      ]);
      const tips = TestBed.inject(Tips);
      const shown: (string | null)[] = [];
      for (const term of terms) {
        term!.focus();
        await new Promise((resolve) => setTimeout(resolve));
        shown.push(tips.current());
      }
      tips.hide();
      expect(shown).toEqual(['Agents that worked in, or have open work in, the team’s projects', 'Open items and steps of each person and their agents, of what they take on at once']);
      expect(terms.map((term) => term!.getAttribute('aria-describedby'))).toEqual(['tm-d-agents', 'tm-d-open']);
      await expectNoAxeViolations(fixture.nativeElement as HTMLElement);
    });
  });

  it('says what the list is in one line and explains Agents and Open in their tips, never in a paragraph (D588)', async () => {
    // An archived project of the team counts as the context line counts it: not at all.
    await withProjects([project('acme/old-fees', 'Old fees', {team: {id: 'team_payments', name: 'Payments'}, status: 'archived'})]);
    const fixture = TestBed.createComponent(TeamPage);
    fixture.componentRef.setInput('team', 'team_payments');
    await fixture.whenStable();
    http().expectOne((request) => request.url === '/v1/reports/team').flush(view);
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    const list = (fixture.nativeElement as HTMLElement).querySelector('.team-list')!;
    expect(visibleText(list.querySelector(':scope > header'))).toBe('People Who works in the team’s project');
    const agents = 'Agents that worked in, or have open work in, the team’s projects';
    const open = 'Open items and steps of each person and their agents, of what they take on at once';
    // The column header at 1440 is a term the keyboard reaches, its tip shown on focus and its words its description.
    const terms = [...list.querySelectorAll<HTMLElement>('.row-head button')];
    expect(terms.map((term) => visibleText(term))).toEqual(['Agents', 'Open']);
    // A head cuts a long word with an ellipsis, but never the focus ring of its term.
    expect(terms.map((term) => getComputedStyle(term.closest('.row-head > *')!).overflow)).toEqual(['visible', 'visible']);
    const tips = TestBed.inject(Tips);
    const shown: (string | null)[] = [];
    for (const term of terms) {
      term.focus();
      await new Promise((resolve) => setTimeout(resolve));
      shown.push(tips.current());
    }
    tips.hide();
    expect(shown).toEqual([agents, open]);
    expect(terms.map((term) => document.getElementById(term.getAttribute('aria-describedby') ?? '')?.textContent)).toEqual([`Agents: ${agents}.`, `Open: ${open}.`]);
    // Each row's own terms are for a phone, where the head is hidden: here they are not shown, and no cell has a tip.
    expect([...list.querySelectorAll('.row-item bt-term')].every((term) => getComputedStyle(term).display === 'none')).toBe(true);
    expect(list.querySelectorAll('.row-item [data-label][data-tip]').length).toBe(0);
    // A screen reader still hears what the columns count: the tip is visual only.
    const described = list.getAttribute('aria-describedby')!;
    expect(list.querySelector(`#${described}`)?.textContent).toBe(`Agents: ${agents}. Open: ${open}.`);
    await expectNoAxeViolations(fixture.nativeElement as HTMLElement);
  });
});
