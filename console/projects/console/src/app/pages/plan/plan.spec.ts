import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import type {AssigneeRef, Plan, PlanWork, Request, WorkUnit} from 'baton-ui';
import {Toasts} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {Projects} from '../../core/projects';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {PlanPage} from './plan';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const ben = {id: 'mbr_ben', display_name: 'Ben Okafor'};
const raj = {id: 'mbr_raj', display_name: 'Raj Mehta'};
const person = (member: {id: string; display_name: string}, away: string | null = null): AssigneeRef => ({kind: 'person', member, team: null, agent: null, away_until: away});
const claude: AssigneeRef = {kind: 'agent', member: ana, team: null, agent: {id: 'agt_ana_claude', host_kind: 'claude', label: 'Claude'}};
const payments: AssigneeRef = {kind: 'team', member: null, team: {id: 'team_payments', name: 'Payments'}, agent: null};

const plan: Plan = {
  id: 'P-launch',
  kind: 'plan',
  project: 'prj_eu',
  title: 'EU fee launch plan',
  state: 'approved',
  version: 4,
  approved_version: 4,
  owner: lea,
  owner_active: true,
  settings: {open_to_take: false, default_accountable: null, milestone: {id: 'mst_pricing', name: 'Pricing proposal', due_date: '2027-01-15', state: 'open'}, version: 2},
  sha256: 'abc',
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-21T08:40:00Z',
};

const unit = (id: string, title: string, extra: Partial<WorkUnit>): WorkUnit =>
  ({unit: `item:${id}`, kind: 'item', id, title, run: null, state: 'ready', responsible: null, accountable: lea, consulted: [], informed: [], overdue: false, capability: 'research', take_requests_open: 0, version: 3, ...extra}) as WorkUnit;

function work(): PlanWork {
  return {
    plan: {id: plan.id, title: plan.title, owner: lea, owner_active: true, open_to_take: false},
    units: [
      unit('RS-bench', 'EU fee benchmarks', {state: 'in_progress', responsible: claude, run: 'run_bench'}),
      {...unit('stp_7', 'Draft the summary', {state: 'pending', run: 'run_bench', capability: 'writing'}), unit: 'step:stp_7', kind: 'step'} as WorkUnit,
      unit('RS-fr', 'Source review for FR fees', {take_requests_open: 1}),
      unit('DOC-rec', '4 Recommendation', {responsible: payments, capability: 'writing'}),
      unit('DAT-elast', 'Fee elasticity by segment', {state: 'backlog', responsible: person(ben), capability: 'data'}),
      unit('F-tests', 'Fee cap tests for DE and NL', {responsible: person(raj, '2027-01-06'), accountable: raj, capability: 'code'}),
    ],
    runs: ['run_bench'],
    totals: {
      by_state: {},
      unassigned: 2,
      overdue: 0,
      blocked: 0,
      take_requests_waiting: 1,
      load: [
        {person: raj, load: {open: 1, capacity: 5}},
        {person: ana, load: {open: 4, capacity: 5}},
        {person: ben, load: {open: 3, capacity: 5}},
      ],
    },
    next_cursor: null,
  } as PlanWork;
}

const takeRequest = {
  id: 'req_take',
  kind: 'take',
  project: 'prj_eu',
  subject: 'item:RS-fr',
  from: {member: ana, agent: null, device: null, session: null, trust: 'console', at: '2026-12-21T09:12:00Z'},
  to: {member: lea, team: null, agent: null},
  text: {text: 'I have the FR sources open already from the benchmarks.', author: ana},
  due_at: '2026-12-22T09:12:00Z',
  state: 'open',
  created_at: '2026-12-21T09:12:00Z',
  version: 1,
  take: {unit: 'item:RS-fr', for: 'person', requester_load: {open: 4, capacity: 5}, decider_basis: 'plan_owner', passed_over: []},
} as unknown as Request;

const candidates = [
  {holder: person(ana), free_capacity: 1, load: {open: 4, capacity: 5}},
  {holder: person(ben), free_capacity: 2, load: {open: 3, capacity: 5}},
  {holder: claude, free_capacity: 1, load: {open: 1, capacity: 3}},
];

interface Fake {
  /** POST and PATCH bodies by URL, in order. */
  readonly writes: {url: string; body: unknown}[];
  distribution: 'fresh' | 'stale';
}

async function serve(fixture: ComponentFixture<unknown>, fake: Fake, reader: string) {
  for (let round = 0; round < 8; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const url = request.request.url;
      const method = request.request.method;
      if (method !== 'GET') {
        fake.writes.push({url, body: request.request.body});
        if (url.endsWith('/distribution') && fake.distribution === 'stale') {
          fake.distribution = 'fresh';
          request.flush({type: 'https://baton.firefly.dev/problems/stale-version', title: 'stale', status: 412, preview: {...preview(), units: preview().units.slice(1)}, differences: ['Ana Ruiz · Claude: capacity 3 → 1']}, {status: 412, statusText: 'Precondition Failed'});
        } else if (url.endsWith('/distribution')) request.flush({distribution: 'dst_1', applied: 2, units: [], warnings: []});
        else if (url.endsWith(':take')) request.flush({outcome: 'taken', unit: work().units[3], request: null, decider: null, passed_over: [], warnings: []});
        else request.flush(url.includes('/requests/') ? takeRequest : {item: null, step: null, warnings: []});
        continue;
      }
      if (url === '/v1/plans/P-launch') request.flush(plan);
      else if (url === '/v1/plans/P-launch/work') request.flush(work());
      else if (url === '/v1/runs/run_bench') request.flush({id: 'run_bench', item: 'RS-bench', steps: [{id: 'stp_7', number: 7, name: 'Draft the summary', state: 'pending'}]});
      else if (url === '/v1/requests') request.flush({items: request.request.params.get('direction') === 'received' && reader === 'lea' ? [takeRequest] : [], next_cursor: null});
      else if (url === '/v1/plans/P-launch/distribution' && request.request.params.get('by') === 'hand') request.flush({...preview(), units: work().units.map((one) => ({unit: one, current: one.responsible, proposed: null, why: 'Pick someone', offered: true, candidates}))});
      else if (url === '/v1/plans/P-launch/distribution') request.flush(preview());
      else if (url === '/v1/teams') request.flush({items: [{id: 'team_payments', name: 'Payments', archived: false, version: 1, members: [{member: lea, role: 'lead'}, {member: ana, role: 'member'}, {member: ben, role: 'member'}]}], next_cursor: null});
      else if (url === '/v1/members') request.flush({items: [{...ana, kind: 'person', status: 'active', org_role: 'member', capabilities: ['research', 'writing'], version: 1}], next_cursor: null});
      else if (url === '/v1/agents' || url.endsWith('/milestones') || url.endsWith('/changelog')) request.flush({items: [], next_cursor: null});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

function preview() {
  const units = work().units;
  return {
    plan: 'P-launch',
    basis: {position: 48210, by: ['capability', 'load'], reassign_not_started: false, inputs_sha256: 'aa'},
    units: [
      {unit: units[2], current: null, proposed: claude, why: 'has research; free capacity 1', offered: true, candidates},
      {unit: units[1], current: null, proposed: person(lea), why: 'has writing; free capacity 1', offered: true, candidates},
      {unit: units[0], current: claude, proposed: null, why: 'work someone is doing changes hands only by a handoff.', offered: false, candidates: []},
    ],
    remaining: 0,
    message: null,
    can_apply: true,
  };
}

async function render(reader: 'lea' | 'ben' = 'lea', fake: Fake = {writes: [], distribution: 'fresh'}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  const reading = reader === 'lea' ? me('admin') : {...me('member'), member: {...me('member').member, id: 'mbr_ben', display_name: 'Ben Okafor'}};
  answer('/v1/me', reading);
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [{...project('acme/eu-fee-launch', 'EU fee launch'), id: 'prj_eu', your_role: reader === 'lea' ? 'maintainer' : 'contributor'}], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(PlanPage);
  fixture.componentRef.setInput('id', 'P-launch');
  await serve(fixture, fake, reader);
  const element = fixture.nativeElement as HTMLElement;
  const rows = () => [...element.querySelectorAll('.units .row-item')] as HTMLElement[];
  const row = (title: string) => rows().find((one) => one.querySelector('.row-link')?.textContent?.includes(title))!;
  return {fixture, element, fake, rows, row, again: () => serve(fixture, fake, reader)};
}

describe('PlanPage, Who does what', () => {
  it('shows the owner who does what, with each step under its item and the reader’s action per unit', async () => {
    const {element, rows, row} = await render('lea');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Lea Park owns it, approved at version 4, for Pricing proposal due Jan 15');
    expect(visibleText(element.querySelector('.page-head .btn.primary'))).toBe('Distribute…');
    expect(element.querySelector('.tabs .count')?.getAttribute('aria-label')).toBe('2 with nobody');
    expect(rows().map((one) => one.classList.contains('step'))).toEqual([false, true, false, false, false, false]);
    expect(visibleText(row('Draft the summary').querySelector('.n') as HTMLElement)).toBe('7');
    expect(visibleText(row('Draft the summary').querySelector('.pick-btn') as HTMLElement)).toBe('Assign…');
    expect(visibleText(row('Source review').querySelector('[data-label="Responsible"]') as HTMLElement)).toContain('Ana asks');
    expect(visibleText(row('EU fee benchmarks').querySelector('[data-label="Responsible"] .trunc') as HTMLElement)).toBe('Ana Ruiz · Claude');
    await expectNoAxeViolations(element);
  });

  it('lists the people on the plan in name order with their load, and an away date instead of it', async () => {
    const {element} = await render('lea');
    const people = [...element.querySelectorAll('.people-load .row-item')].map((one) => visibleText(one as HTMLElement).replace(/^[A-Z]{2} /, ''));
    expect(people).toEqual(['Ana Ruiz 4 of 5', 'Ben Okafor 3 of 5', 'Raj Mehta Away until Jan 6']);
  });

  it('puts the take requests the owner decides first, and accepts one', async () => {
    const {element, fake, again} = await render('lea');
    const card = element.querySelector('.queue .card') as HTMLElement;
    expect(visibleText(card.querySelector('h3') as HTMLElement)).toBe('Ana asks to take Source review for FR fees');
    expect(visibleText(card.querySelector('.meta') as HTMLElement)).toBe('Today at 10:12; Ana has 4 of 5 open');
    (card.querySelector('footer .btn') as HTMLButtonElement).click();
    await again();
    expect(fake.writes).toEqual([{url: '/v1/requests/req_take:answer', body: {accept: true}}]);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Accepted. Ana Ruiz is responsible for Source review for FR fees; Ana is told, with the request as the reason.');
  });

  it('offers a contributor Ask to take it, Take it on the team’s work and Hand back… on their own, and no Distribute', async () => {
    const {element, row} = await render('ben');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Lea Park owns it and decides who does what');
    expect(element.querySelector('.page-head .btn.primary')).toBeNull();
    expect(visibleText(row('Draft the summary').querySelector('.pick-btn') as HTMLElement)).toBe('Ask to take it');
    expect(visibleText(row('4 Recommendation').querySelector('.pick-btn') as HTMLElement)).toBe('Take it');
    expect(visibleText(row('Fee elasticity').querySelector('.pick-btn') as HTMLElement)).toBe('Hand back…');
    expect(row('Fee cap tests').querySelector('.pick-btn')).toBeNull();
  });

  it('assigns nobody’s work at once, without a reason', async () => {
    const {row, fake, again} = await render('lea');
    const picker = row('Draft the summary');
    (picker.querySelectorAll<HTMLButtonElement>('.opt-row')[1]).click();
    await again();
    expect(fake.writes).toEqual([{url: '/v1/runs/run_bench/steps/stp_7:assign', body: {responsible: {member: 'mbr_ben'}, base_version: 3}}]);
  });

  it('asks for a reason before handing work back, and sends it', async () => {
    const {element, row, fake, again} = await render('ben');
    (row('Fee elasticity').querySelector('.pick-btn') as HTMLButtonElement).click();
    await again();
    const dialog = element.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    expect(visibleText(dialog.querySelector('h1') as HTMLElement)).toBe('Hand back Fee elasticity by segment?');
    expect([...dialog.querySelectorAll('.consequences li')].map((li) => visibleText(li as HTMLElement))).toEqual([
      'It goes back to nobody, and anyone in EU fee launch can ask to take it.',
      'Lea Park, who answers for it, is told, with your reason.',
    ]);
    const field = dialog.querySelector('textarea') as HTMLTextAreaElement;
    field.value = 'Out of scope for the Jan 15 proposal.';
    field.dispatchEvent(new Event('input'));
    await again();
    (dialog.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await again();
    expect(fake.writes).toEqual([{url: '/v1/items/DAT-elast:assign', body: {responsible: null, reason: 'Out of scope for the Jan 15 proposal.', base_version: 3}}]);
  });
  it('opens the unit’s sheet from its More menu to reassign it', async () => {
    const {element, row, again} = await render('lea');
    (row('Fee cap tests').querySelector('button[aria-label^="More for"]') as HTMLButtonElement).click();
    await again();
    const menu = element.querySelector('#wdw-menu') as HTMLElement;
    [...menu.querySelectorAll<HTMLButtonElement>('button')].find((button) => button.textContent?.includes('Reassign'))!.click();
    await again();
    const sheet = element.querySelector('bt-sheet dialog') as HTMLDialogElement;
    expect(sheet.open).toBe(true);
    expect(visibleText(sheet.querySelector('h2') as HTMLElement)).toBe('Fee cap tests for DE and NL');
  });
});

describe('PlanPage, Distribute', () => {
  async function openDistribute(fake: Fake) {
    const rendered = await render('lea', fake);
    (rendered.element.querySelector('.page-head .btn.primary') as HTMLButtonElement).click();
    await rendered.again();
    const dialog = rendered.element.querySelector('bt-distribute-dialog dialog') as HTMLDialogElement;
    return {...rendered, dialog};
  }

  it('shows the result before it applies: Now, After and Why, what stays, and the count of what it changes', async () => {
    const {dialog} = await openDistribute({writes: [], distribution: 'fresh'});
    expect(visibleText(dialog.querySelector('h1') as HTMLElement)).toBe('Distribute the open work of EU fee launch plan?');
    const rows = [...dialog.querySelectorAll('.preview .row-item')].map((one) => [...one.querySelectorAll('.cell')].map((cell) => visibleText((cell.querySelector('.trunc') ?? cell) as HTMLElement)));
    expect(rows).toEqual([
      ['Source review for FR fees', 'Nobody', 'Ana Ruiz · Claude', 'has research; free capacity 1'],
      ['Step 7, Draft the summary', 'Nobody', 'Lea Park', 'has writing; free capacity 1'],
    ]);
    expect(visibleText(dialog.querySelector('.left-alone summary') as HTMLElement)).toBe('1 unit stays as they are');
    expect(visibleText(dialog.querySelector('label[for="dd-reason"]') as HTMLElement)).toBe('Why, shown to the 2 people it changes');
    expect(visibleText(dialog.querySelector('button[type="submit"]') as HTMLElement)).toBe('Apply to 2 units');
  });

  it('keeps the dialog open with the fresh preview and what changed when the preview went stale', async () => {
    const fake: Fake = {writes: [], distribution: 'stale'};
    const {dialog, again} = await openDistribute(fake);
    const field = dialog.querySelector('textarea') as HTMLTextAreaElement;
    field.value = 'Ana is out until Thursday; spreading her steps.';
    field.dispatchEvent(new Event('input'));
    await again();
    (dialog.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await again();
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('bt-banner') as HTMLElement)).toBe(
      'Something changed since this preview, so nothing was applied Ana Ruiz · Claude: capacity 3 → 1. The preview below is new; check it and apply again.',
    );
    expect(dialog.querySelectorAll('.preview .row-item').length).toBe(1);
    expect(visibleText(dialog.querySelector('button[type="submit"]') as HTMLElement)).toBe('Apply to 1 unit');
  });
});
