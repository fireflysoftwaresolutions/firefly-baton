import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {page, userEvent} from 'vitest/browser';
import {Toasts, type MemberRef, type SessionLogLine, type StandupReport} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {StandupPage} from './standup';

const ana: MemberRef = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const ben: MemberRef = {id: 'mbr_ben', display_name: 'Ben Okafor'};
const cara: MemberRef = {id: 'mbr_cara', display_name: 'Cara Lind'};
const lea: MemberRef = {id: 'mbr_lea', display_name: 'Lea Park'};

const note: SessionLogLine = {
  id: 'sll_ana',
  project: 'prj_eu',
  attribution: {member: ana, agent: {id: 'agt', host_kind: 'mcp:claude-ai'}, device: {name: 'claude.ai', kind: 'connector'}, session: null, trust: 'mcp_connector', at: '2026-12-18T16:05:00Z'},
  outcome: {text: 'Desk research done: 14 entries in EU fee benchmarks, version 3. Next: fact checks for DE and FR.', author: ana},
  commits: [],
  at: '2026-12-18T16:05:00Z',
};
const entry = (member: MemberRef, extra: Partial<StandupReport['entries'][number]>): StandupReport['entries'][number] => ({
  member,
  project: 'prj_eu',
  closed: [],
  started: [],
  blocked: [],
  results: [],
  handoffs: [],
  session_lines: [],
  ...extra,
});
const friday: StandupReport = {
  since: '2026-12-18T00:00:00+01:00',
  time_zone: 'Europe/Madrid',
  entries: [
    entry(ana, {closed: ['RES-1'], started: ['RES-2'], handoffs: ['hof_1'], session_lines: [note]}),
    entry(ben, {results: ['res_1']}),
    entry(cara, {blocked: ['FEA-1']}),
    entry(lea, {closed: ['DOC-1']}),
  ],
  titles: {
    'RES-1': {kind: 'item', title: 'Desk research', item_type: 'research', item_state: 'done'},
    'RES-2': {kind: 'item', title: 'EU fee benchmarks', item_type: 'research', item_state: 'in_progress'},
    'FEA-1': {kind: 'item', title: 'Cap EU fees in the fee engine', item_type: 'feature', item_state: 'blocked'},
    'DOC-1': {kind: 'item', title: '1 Summary', item_type: 'document', item_state: 'done'},
    res_1: {kind: 'result', title: 'sales.orders, version 11', result_kind: 'dataset_version'},
    hof_1: {kind: 'handoff', title: 'Fact check of DE fees', handoff_state: 'accepted', sender: ana, receiver: ben},
  },
};
const itemTypes = [
  {key: 'research', name: 'Research'},
  {key: 'document', name: 'Writing'},
  {key: 'feature', name: 'Feature'},
];
const teams = {
  items: [
    {id: 'team_payments', name: 'Payments', archived: false, members: [ana, ben, lea].map((member) => ({member, role: member === lea ? 'lead' : 'member'}))},
    {id: 'team_ledger', name: 'Ledger', archived: false, members: [{member: cara, role: 'member'}]},
  ],
  next_cursor: null,
};
const members = {items: [ana, ben, cara, lea].map((one) => ({...one, capabilities: [one === ben ? 'data' : one === cara ? 'software' : one === lea ? 'writing' : 'research']})), next_cursor: null};

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  for (let round = 0; round < 4; round++) {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

const reads = () => http().match((request) => request.url === '/v1/reports/standup');

/** Opens the Standup of EU fee launch (its time zone Europe/Madrid unless `zone` says otherwise) and answers its reads. */
async function open(reply: StandupReport | number | null = friday, inputs: Record<string, string> = {}, zone = 'Europe/Madrid') {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const signedIn = TestBed.inject(ConsoleSession).load();
  answer('/v1/me', me('member'));
  await signedIn;
  const loaded = TestBed.inject(Projects).load();
  answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', time_zone: zone})], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(StandupPage);
  fixture.componentRef.setInput('org', 'acme');
  fixture.componentRef.setInput('project', 'eu-fee-launch');
  for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
  document.body.append(fixture.nativeElement);
  await settle(fixture);
  answer('/v1/item-types', itemTypes);
  answer('/v1/teams', teams);
  answer('/v1/members', members);
  if (reply !== null) {
    for (const request of reads()) {
      if (typeof reply === 'number') request.flush({type: 'https://baton.firefly.dev/problems/unavailable', title: 'x', status: reply}, {status: reply, statusText: 'Error'});
      else request.flush(reply);
    }
  }
  await settle(fixture);
  return fixture;
}

const element = (fixture: {nativeElement: HTMLElement}) => fixture.nativeElement;
const context = (fixture: {nativeElement: HTMLElement}) => visibleText(element(fixture).querySelector('.context'));

describe('History, Standup', () => {
  afterEach(() => document.querySelectorAll('bt-standup-page').forEach((one) => one.remove()));

  it('reads the previous weekday, from its start to the next day’s start in the project’s time zone', async () => {
    await open(null, {}, 'America/New_York');
    const [read] = reads();
    expect(read.request.params.get('since')).toBe('2026-12-18T05:00:00.000Z');
    expect(read.request.params.get('as_of')).toBe('2026-12-19T05:00:00.000Z');
    expect(read.request.params.get('project')).toBe('prj_eu');
    expect(read.request.params.get('tz')).toBe('America/New_York');
  });

  it('shows one card per person in name order, each group a term and each entry its work and detail', async () => {
    const fixture = await open();
    const cards = [...element(fixture).querySelectorAll<HTMLElement>('section.standup-person')];
    expect(cards.map((card) => visibleText(card.querySelector('h3')))).toEqual(['Ana Ruiz', 'Ben Okafor', 'Cara Lind', 'Lea Park (you)']);
    expect(cards[0].getAttribute('aria-labelledby')).toBe(cards[0].querySelector('h3')!.id);
    const terms = [...cards[0].querySelectorAll('dl > dt')].map((term) => visibleText(term));
    expect(terms).toEqual(['Closed', 'Started', 'Handoffs', 'Notes']);
    const first = cards[0].querySelector('dl > dd')!;
    expect(visibleText(first)).toBe('Desk research Research');
    expect(first.querySelector('a')!.getAttribute('href')).toBe('/items/RES-1');
    expect(visibleText(cards[0].querySelector('.standup-note'))).toContain('Claude in claude.ai · 17:05');
    expect(visibleText(cards[0].querySelector('.meta'))).toBe('Payments team, research');
    expect(context(fixture)).toBe('4 people worked in EU fee launch on Fri, Dec 18; Cap EU fees in the fee engine is blocked');
    await expectNoAxeViolations(element(fixture));
  });

  it('names the day in full on its button, moves a day back, and offers no next day on today', async () => {
    const fixture = await open();
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    expect(page.getByRole('group', {name: 'Day'}).getByRole('button', {name: 'Standup day, Fri, Dec 18', exact: true}).query()).not.toBeNull();
    expect(page.getByRole('button', {name: 'Standup day, Fri, Dec 18'}).element().getAttribute('aria-describedby')).toBe('standup-day-whole');
    expect(visibleText(document.getElementById('standup-day-whole'))).toBe('');
    expect(document.getElementById('standup-day-whole')!.textContent).toBe('Friday, December 18, 2026');
    await userEvent.click(page.getByRole('button', {name: 'Previous day'}));
    expect(navigate).toHaveBeenCalledWith([], {queryParams: {day: '2026-12-17', as_of: null}, queryParamsHandling: 'merge'});
    expect(page.getByRole('button', {name: 'Next day'}).query()).not.toBeNull();
    fixture.componentRef.setInput('day', '2026-12-21');
    await settle(fixture);
    expect(page.getByRole('button', {name: 'Next day'}).query()).toBeNull();
  });

  it('reads today up to now, with no moment', async () => {
    await open(null, {day: '2026-12-21'});
    const [read] = reads();
    expect(read.request.params.get('since')).toBe('2026-12-20T23:00:00.000Z');
    expect(read.request.params.has('as_of')).toBe(false);
  });

  it('shows the loading cards while the day reads, busy and inert', async () => {
    const fixture = await open(null);
    expect(context(fixture)).toBe('Loading the standup for Fri, Dec 18…');
    const skeleton = element(fixture).querySelector('.standup-loading')!;
    expect(skeleton.getAttribute('aria-busy')).toBe('true');
    expect(skeleton.hasAttribute('inert')).toBe(true);
    expect(skeleton.querySelectorAll('.card')).toHaveLength(2);
  });

  it('says what fills the standup on a day with nothing, and offers the weekday before it', async () => {
    const fixture = await open({...friday, entries: [], titles: {}}, {day: '2026-12-20'});
    expect(context(fixture)).toBe('Nothing was recorded in EU fee launch on Sun, Dec 20');
    expect(visibleText(element(fixture).querySelector('.empty h2'))).toBe('What fills the standup');
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    await userEvent.click(page.getByRole('button', {name: 'Show Fri, Dec 18'}));
    expect(navigate).toHaveBeenCalledWith([], {queryParams: {day: '2026-12-18', as_of: null}, queryParamsHandling: 'merge'});
  });

  it('shows the error banner when the day cannot load, and reads it again on Try again', async () => {
    const fixture = await open(500);
    expect(visibleText(element(fixture).querySelector('bt-banner'))).toContain('baton could not load the standup for Fri, Dec 18');
    await userEvent.click(page.getByRole('button', {name: 'Try again'}));
    await settle(fixture);
    expect(reads()).toHaveLength(1);
  });

  // baton answers 422 to a person or team in a form it does not read (?team=payments): the same read would fail again.
  it.each([
    ['team', 'payments'],
    ['person', 'ben'],
  ])('shows a %s filter baton cannot read once, offers everyone’s standup, and does not read it again', async (param, value) => {
    vi.useFakeTimers({toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true});
    try {
      const fixture = await open(422, {[param]: value});
      const banner = element(fixture).querySelector('bt-banner')!;
      expect(visibleText(banner.querySelector('.heading'))).toBe('baton could not read the filter in this link');
      expect(visibleText(banner)).not.toContain('tries again');
      await vi.advanceTimersByTimeAsync(10_000);
      await settle(fixture);
      expect(reads()).toEqual([]);
      const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
      await userEvent.click(page.getByRole('button', {name: 'Show everyone'}));
      expect(navigate).toHaveBeenCalledWith([], {queryParams: {person: null, team: null}, queryParamsHandling: 'merge'});
      await expectNoAxeViolations(element(fixture));
    } finally {
      vi.useRealTimers();
    }
  });

  it('sends the person filter as member, narrows by team, and says who recorded nothing', async () => {
    const fixture = await open(null, {person: 'mbr_cara'});
    const [read] = reads();
    expect(read.request.params.get('member')).toBe('mbr_cara');
    read.flush({...friday, entries: [entry(cara, {blocked: ['FEA-1']})]});
    await settle(fixture);
    expect(context(fixture)).toBe('1 person matches: Cara Lind in EU fee launch on Fri, Dec 18');
    expect(visibleText(element(fixture).querySelector('.filters-on'))).toContain('Cara Lind');
    expect(page.getByRole('button', {name: 'Filter 1 on', exact: true}).query()).not.toBeNull();
    await expectNoAxeViolations(element(fixture));

    fixture.componentRef.setInput('person', undefined);
    fixture.componentRef.setInput('team', 'team_ledger');
    await settle(fixture);
    const [byTeam] = reads();
    expect([byTeam.request.params.get('team'), byTeam.request.params.has('member')]).toEqual(['team_ledger', false]);
    byTeam.flush({...friday, entries: []});
    await settle(fixture);
    expect(context(fixture)).toBe('Nobody matches these filters on Fri, Dec 18');
    expect(visibleText(element(fixture).querySelector('.empty'))).toContain('Nobody in Ledger recorded anything in EU fee launch that day.');
    expect(page.getByRole('button', {name: 'Clear filters'}).query()).not.toBeNull();
  });

  it('opens with the Person and Team filters of the address chosen in their lists, once the lists load', async () => {
    const fixture = await open(friday, {person: 'mbr_cara', team: 'team_ledger'});
    const [person, team] = [...element(fixture).querySelectorAll<HTMLSelectElement>('#standup-filter select')];
    expect([person.value, team.value]).toEqual(['mbr_cara', 'team_ledger']);
    expect([visibleText(person.selectedOptions[0]), visibleText(team.selectedOptions[0])]).toEqual(['Cara Lind', 'Ledger']);
  });

  it('copies the server’s Markdown of the same day and filters, and says so', async () => {
    const fixture = await open(friday, {person: 'mbr_ana'});
    const write = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
    await userEvent.click(page.getByRole('button', {name: 'Copy as Markdown'}));
    const markdown = http().expectOne((request) => request.url === '/v1/reports/standup' && request.params.get('format') === 'markdown');
    expect(markdown.request.params.get('since')).toBe('2026-12-17T23:00:00.000Z');
    expect(markdown.request.params.get('member')).toBe('mbr_ana');
    markdown.flush('## Ana Ruiz\n- Closed: Desk research');
    await settle(fixture);
    expect(write).toHaveBeenCalledWith('## Ana Ruiz\n- Closed: Desk research');
    expect(TestBed.inject(Toasts).message()?.text).toBe('Copied the standup for Fri, Dec 18 as Markdown.');
  });

  it('copies the Markdown of the Team filter’s people only, as the page shows them', async () => {
    const fixture = await open(null, {team: 'team_ledger'});
    const [read] = reads();
    expect(read.request.params.get('team')).toBe('team_ledger');
    read.flush({...friday, entries: [entry(cara, {blocked: ['FEA-1']})]});
    await settle(fixture);
    expect([...element(fixture).querySelectorAll('section.standup-person h3')].map((name) => visibleText(name))).toEqual(['Cara Lind']);
    vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
    await userEvent.click(page.getByRole('button', {name: 'Copy as Markdown'}));
    const markdown = http().expectOne((request) => request.url === '/v1/reports/standup' && request.params.get('format') === 'markdown');
    expect(markdown.request.params.get('team')).toBe('team_ledger');
  });

  it('shows the Markdown in a dialog when the browser refuses the clipboard', async () => {
    const fixture = await open();
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new DOMException('denied', 'NotAllowedError'));
    await userEvent.click(page.getByRole('button', {name: 'Copy as Markdown'}));
    http().expectOne((request) => request.params.get('format') === 'markdown').flush('## Ana Ruiz');
    await settle(fixture);
    const dialog = element(fixture).querySelector<HTMLDialogElement>('dialog.standup-markdown')!;
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h2'))).toBe('The standup for Fri, Dec 18 as Markdown');
    const field = dialog.querySelector('textarea')!;
    expect(field.readOnly).toBe(true);
    expect(field.value).toBe('## Ana Ruiz');
  });

  it('says so when the server makes no Markdown', async () => {
    const fixture = await open();
    await userEvent.click(page.getByRole('button', {name: 'Copy as Markdown'}));
    http().expectOne((request) => request.params.get('format') === 'markdown').flush({type: 'x', title: 'x', status: 503}, {status: 503, statusText: 'Error'});
    await settle(fixture);
    expect(TestBed.inject(Toasts).message()?.text).toBe('baton could not make the Markdown. Try again.');
  });

  it('shows eight entries of a long group and opens the rest in place, focus on the first new one', async () => {
    const ids = Array.from({length: 22}, (_, index) => `RES-${index + 10}`);
    const titles = Object.fromEntries(ids.map((id, index) => [id, {kind: 'item' as const, title: `Closed work ${index + 1}`, item_type: 'research', item_state: 'done' as const}]));
    const fixture = await open({...friday, entries: [entry(ana, {closed: ids})], titles});
    const card = element(fixture).querySelector('section.standup-person')!;
    expect(card.querySelectorAll('dd.standup-entry')).toHaveLength(8);
    await userEvent.click(page.getByRole('button', {name: 'Show 14 more closed'}));
    await settle(fixture);
    expect(card.querySelectorAll('dd.standup-entry')).toHaveLength(22);
    expect(document.activeElement?.textContent?.trim()).toBe('Closed work 9');
  });

  it('shows an id the titles map does not name as it is, with no link', async () => {
    const fixture = await open({...friday, entries: [entry(ana, {closed: ['DOC-ii8w0bz1ksqe']})], titles: {}});
    const row = element(fixture).querySelector('dd.standup-entry')!;
    expect(row.querySelector('a')).toBeNull();
    expect(visibleText(row.querySelector('code'))).toBe('DOC-ii8w0bz1ksqe');
    expect(visibleText(row)).toContain('Not open to you, or removed');
  });

  it('reads a report without a titles map as an empty one: every id as it is, with no link, each card in its place', async () => {
    const withoutTitles: StandupReport = {...friday};
    delete withoutTitles.titles;
    const fixture = await open(withoutTitles);
    const cards = [...element(fixture).querySelectorAll('section.standup-person')];
    expect(cards.map((card) => visibleText(card.querySelector('h3')))).toEqual(['Ana Ruiz', 'Ben Okafor', 'Cara Lind', 'Lea Park (you)']);
    const rows = [...element(fixture).querySelectorAll('dd.standup-entry')].filter((row) => row.querySelector('code'));
    expect(rows.map((row) => visibleText(row.querySelector('code')))).toEqual(['RES-1', 'RES-2', 'hof_1', 'res_1', 'FEA-1', 'DOC-1']);
    expect(rows.every((row) => row.querySelector('a') === null && visibleText(row).includes('Not open to you, or removed'))).toBe(true);
  });

  it('lists History’s two views, Standup the current one', async () => {
    const fixture = await open();
    const tabs = [...element(fixture).querySelectorAll('nav.tabs a')];
    expect(tabs.map((tab) => visibleText(tab))).toEqual(['Results', 'Standup']);
    expect(tabs[1].getAttribute('aria-current')).toBe('page');
    expect(tabs[0].getAttribute('href')).toBe('/projects/acme/eu-fee-launch/history');
  });
});
