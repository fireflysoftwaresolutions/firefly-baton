import {TestBed} from '@angular/core/testing';
import type {TeamView} from 'baton-ui';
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
      agents: [{agent: {id: 'agt_1', member: lea, host_kind: 'claude', label: 'Claude Cowork', version: 1}, live_sessions: []}],
      availability: null,
      load: {open: 4, capacity: 5},
      now: {items_in_progress: [], steps_running: [], claims_held: 0},
    },
  ],
};

async function withProjects() {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch', {team: {id: 'team_payments', name: 'Payments'}}), project('acme/ledger', 'Ledger', {team: {id: 'team_ledger', name: 'Ledger'}})], next_cursor: null});
  await loading;
}

describe('team words', () => {
  it('says what a person can do, their room and when they are away, never as a ranking', () => {
    expect(canDo(['data', 'software', 'review'])).toBe('Data analysis, software and review');
    expect(canDo([])).toBe('Nothing listed yet');
    expect(loadWords({open: 6, capacity: 5})).toEqual({text: '6 of 5 open', over: true});
    expect(availabilityWords({away: true, until: '2027-01-06', next: null})).toEqual({text: 'Away until Jan 6', away: true});
    expect(availabilityWords(null)).toEqual({text: 'Here', away: false});
    expect(teamContext(view, [project('acme/eu-fee-launch', 'EU fee launch', {team: {id: 'team_payments', name: 'Payments'}})])).toBe('Led by Lea Park; 2 people and 1 agent, working in 1 project');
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
    expect(element.querySelector('a.row-link')?.getAttribute('href')).toBe('/teams/team_payments');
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
    expect(visibleText(rows[0].querySelector('[data-label=Agents]'))).toBe('LP 1 agent');
    expect(rows[0].querySelector('[data-label=Agents] .vh')?.textContent).toBe(': Claude Cowork');
    expect(visibleText(rows[1].querySelector('.capacity'))).toBe('6 of 5 open');
    expect(rows[1].querySelector('.capacity')?.classList).toContain('over');
    expect(visibleText(rows[1].querySelector('[data-label=Availability]'))).toBe('Away until Jan 6');
    rows[0].querySelector<HTMLButtonElement>('.row-link')!.click();
    await fixture.whenStable();
    const sheet = element.querySelector('dialog.sheet') as HTMLDialogElement;
    expect(sheet.open).toBe(true);
    expect(visibleText(sheet.querySelector('h2'))).toBe('Lea Park');
    await expectNoAxeViolations(element);
  });
});
