import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {page} from 'vitest/browser';
import type {AssigneeRef, Plan, PlanRevision, PlanWork, Request, WorkUnit} from 'baton-ui';
import {expectNoAxeViolations, spokenText, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {Projects} from '../../core/projects';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {PlanPage} from './plan';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const ben = {id: 'mbr_ben', display_name: 'Ben Okafor'};
const raj = {id: 'mbr_raj', display_name: 'Raj Mehta'};
const tom = {id: 'mbr_tom', display_name: 'Tom Nguyen'};
const person = (member: {id: string; display_name: string}, away: string | null = null): AssigneeRef => ({kind: 'person', member, team: null, agent: null, away_until: away});
const claude: AssigneeRef = {kind: 'agent', member: ana, team: null, agent: {id: 'agt_ana_claude', host_kind: 'mcp:claude-ai', label: 'Claude'}};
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
      {...unit('stp_7', 'Draft the summary', {state: 'pending', run: 'run_bench', capability: 'writing', due_date: '2027-01-15'}), unit: 'step:stp_7', kind: 'step'} as WorkUnit,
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
  /** The plan the server sends, when not the approved one. */
  plan?: Plan;
  /** The plan's revisions, newest first. */
  revisions?: PlanRevision[];
  /** The status the plan's read answers with instead, as a server that is down for a moment would. */
  planFails?: number;
  /** The status the read of the plan's work answers with instead. */
  workFails?: number;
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
      const fails = url === '/v1/plans/P-launch' ? fake.planFails : url === '/v1/plans/P-launch/work' ? fake.workFails : undefined;
      // As baton's server answers: the request id in instance, and an unexpected error as unavailable with status 500.
      if (fails) request.flush({type: 'https://baton.firefly.dev/problems/unavailable', title: fails === 500 ? 'Internal error' : 'unavailable', status: fails, instance: 'req-7c2e91d04a5b3f86', slug: 'unavailable'}, {status: fails, statusText: 'Failed'});
      else if (url === '/v1/plans/P-launch') request.flush(fake.plan ?? plan);
      else if (url === '/v1/plans/P-launch/revisions') request.flush({items: fake.revisions ?? [], next_cursor: null});
      else if (url === '/v1/board') request.flush(board());
      else if (url === '/v1/projects/prj_eu/grants') request.flush([{member: tom, role: 'contributor'}, {member: ben, role: 'contributor'}]);
      else if (url === '/v1/plans/P-launch/work') request.flush(work());
      else if (url === '/v1/runs/run_bench') request.flush({id: 'run_bench', item: 'RS-bench', steps: [{id: 'stp_7', number: 7, name: 'Draft the summary', state: 'pending', needs: [{type: 'check', detail: 'A passed fact check of every finding, 1 of 3 passed'}, {type: 'input', detail: 'The scope is written in the item'}]}]});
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

/** The project's board by person, as the Work page reads it: the lanes Give to… takes people's open work from. */
function board() {
  const lane = (key: string, kind: 'person' | 'team', holder: AssigneeRef, load: {open: number; capacity: number} | null, open = 0) => ({key, kind, holder, load, cells: [{column: 'todo', cards: Array.from({length: open}, (_, index) => ({id: `T-${key}-${index}`, state: 'ready'}))}]});
  return {
    project: 'prj_eu',
    by: 'person',
    columns: [],
    lanes: [lane('person:mbr_lea', 'person', person(lea), {open: 4, capacity: 5}), lane('person:mbr_raj', 'person', person(raj, '2027-01-06'), {open: 1, capacity: 5}), lane('team:team_payments', 'team', payments, null, 1)],
  };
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

describe('PlanPage, when it cannot load', () => {
  it('names the plan in its page banner when the plan itself fails to load, with Try again, which loads it', async () => {
    const fake: Fake = {writes: [], distribution: 'fresh', planFails: 503};
    const {element, again} = await render('lea', fake);
    const banner = element.querySelector('bt-banner') as HTMLElement;
    expect(visibleText(banner.querySelector('.heading'))).toBe('baton could not load this plan');
    expect([...banner.querySelectorAll('button')].map((button) => visibleText(button))).toEqual(['Try again']);
    expect(element.querySelector('.tabs')).toBeNull();
    fake.planFails = undefined;
    (banner.querySelector('button') as HTMLButtonElement).click();
    await again();
    expect(element.querySelector('bt-banner')).toBeNull();
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Lea Park owns it, approved at version 4, for Pricing proposal due Jan 15');
  });

  it('keeps the tab’s own words and Retry in place when only who does what fails to load', async () => {
    const {element} = await render('lea', {writes: [], distribution: 'fresh', workFails: 503});
    const banner = element.querySelector('bt-banner') as HTMLElement;
    expect(visibleText(banner.querySelector('.heading'))).toBe('Who does what could not load');
    expect([...banner.querySelectorAll('button')].map((button) => visibleText(button))).toEqual(['Retry']);
    expect(element.querySelector('.tabs')).not.toBeNull();
  });

  it('offers Copy details beside Try again when the plan fails with an error the console has no sentence for, and copies what an admin needs', async () => {
    vi.useFakeTimers({now: new Date('2026-12-21T09:42:07Z'), toFake: ['Date']});
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => void writes.push(text));
    try {
      const {element, fixture} = await render('lea', {writes: [], distribution: 'fresh', planFails: 500});
      const banner = element.querySelector('bt-banner') as HTMLElement;
      expect(visibleText(banner.querySelector('.heading'))).toBe('baton could not load this plan');
      const buttons = [...banner.querySelectorAll('button')];
      expect(buttons.map((button) => visibleText(button))).toEqual(['Try again', 'Copy details']);
      buttons[1].click();
      await fixture.whenStable();
      expect(writes).toEqual(['type: unavailable\nstatus: 500\ntime: 2026-12-21T09:42:07.000Z\nrequest: req-7c2e91d04a5b3f86']);
      await expectNoAxeViolations(banner);
    } finally {
      vi.useRealTimers();
    }
  });

  it('offers Copy details beside Retry in place when only who does what fails with such an error', async () => {
    const {element} = await render('lea', {writes: [], distribution: 'fresh', workFails: 500});
    const banner = element.querySelector('bt-banner') as HTMLElement;
    expect(visibleText(banner.querySelector('.heading'))).toBe('Who does what could not load');
    expect([...banner.querySelectorAll('button')].map((button) => visibleText(button))).toEqual(['Retry', 'Copy details']);
    expect(element.querySelector('.tabs')).not.toBeNull();
  });
});

describe('PlanPage, Who does what', () => {
  it('keeps an agent’s holder on one line with its Give to…, the name cut and whole on hover', async () => {
    const {row} = await render('lea');
    const cell = row('EU fee benchmarks').querySelector('[data-label="Responsible"]') as HTMLElement;
    const holder = cell.querySelector('.holder') as HTMLElement;
    const name = holder.querySelector('.trunc') as HTMLElement;
    const give = holder.querySelector('button[aria-label="Give EU fee benchmarks to…"]') as HTMLElement;
    expect(getComputedStyle(holder).flexWrap).toBe('nowrap');
    expect(Math.abs(give.getBoundingClientRect().top + give.getBoundingClientRect().height / 2 - (name.getBoundingClientRect().top + name.getBoundingClientRect().height / 2))).toBeLessThan(2);
    expect(name.getAttribute('data-tip')).toBe('Ana Ruiz · Claude');
  });


  it('shows the owner who does what, with each step under its item and the reader’s action per unit', async () => {
    const {element, rows, row} = await render('lea');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Lea Park owns it, approved at version 4, for Pricing proposal due Jan 15');
    expect(visibleText(element.querySelector('.page-head .btn.primary'))).toBe('Distribute…');
    expect(element.querySelector('.tabs .count')?.getAttribute('aria-label')).toBe('2 with nobody');
    expect(rows().map((one) => one.classList.contains('step'))).toEqual([false, true, false, false, false, false]);
    expect(visibleText(row('Draft the summary').querySelector('.n') as HTMLElement)).toBe('7');
    // One way to give work everywhere: the board's Give to…, named for its work, and no picker on the plan's rows.
    expect(row('Draft the summary').querySelector('button[aria-label="Give Draft the summary to…"]')).not.toBeNull();
    expect(element.querySelector('.units bt-assignee-picker')).toBeNull();
    expect(visibleText(row('Source review').querySelector('[data-label="Responsible"]') as HTMLElement)).toContain('Ana asks to take');
    expect(visibleText(row('EU fee benchmarks').querySelector('[data-label="Responsible"] .trunc') as HTMLElement)).toBe('Ana Ruiz · Claude');
    await expectNoAxeViolations(element);
  });

  it('names a draft whose approval a revision reset a draft again in the owner’s context, as the server sends it', async () => {
    const revision = (version: number, reset: number | null) =>
      ({version, sha256: `${version}a7d`, body_changed: true, approval_reset_from: reset, reason: {text: 'Add partial refunds', author: lea}, attribution: {member: lea, agent: null, device: null, session: null, trust: 'device_hook', at: '2026-12-21T08:00:00Z'}, created_at: '2026-12-21T08:00:00Z'}) as PlanRevision;
    // The server clears approved_version when a revision resets the approval; only the revisions keep it.
    const draft: Plan = {...plan, state: 'draft', version: 5, approved_version: null, approved_by: null};
    const {element} = await render('lea', {writes: [], distribution: 'fresh', plan: draft, revisions: [revision(5, null), revision(4, 2), revision(3, null)]});
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Lea Park owns it, a draft again after version 2, for Pricing proposal due Jan 15');
  });

  it('lists the people on the plan in name order with their load, and an away date instead of it', async () => {
    const {element} = await render('lea');
    const people = [...element.querySelectorAll('.people-load .row-item')].map((one) => visibleText(one as HTMLElement).replace(/^[A-Z]{2} /, ''));
    expect(people).toEqual(['Ana Ruiz 4 of 5', 'Ben Okafor 3 of 5', 'Raj Mehta Away until Jan 6']);
  });

  it('shows a request to take on its row, answered in the Inbox, with no take request cards on the plan (D250)', async () => {
    const {element, row} = await render('lea');
    expect(element.querySelector('.queue')).toBeNull();
    const asked = row('Source review for FR fees');
    expect([...asked.querySelectorAll('bt-state-chip')].map((chip) => visibleText(chip as HTMLElement))).toContain('Ana asks to take');
    const answer = asked.querySelector('a[href="/inbox"]') as HTMLAnchorElement;
    expect(visibleText(answer)).toBe('Answer in your inbox');
  });

  it('wraps a request’s link under the responsible’s values on a phone, not under the column’s caption', async () => {
    await page.viewport(390, 844);
    try {
      const {row} = await render('lea');
      const cell = row('Source review for FR fees').querySelector('[data-label="Responsible"]') as HTMLElement;
      const first = cell.querySelector('.nobody') as HTMLElement;
      const link = cell.querySelector('a[href="/inbox"]') as HTMLElement;
      expect(link.getBoundingClientRect().top).toBeGreaterThan(first.getBoundingClientRect().bottom);
      expect(Math.round(link.getBoundingClientRect().left)).toBe(Math.round(first.getBoundingClientRect().left));
    } finally {
      await page.viewport(1440, 900);
    }
  });

  for (const [width, height] of [[390, 844], [1440, 900]]) {
    it(`starts a text action on its own line at the Responsible column’s edge at ${width} px, with a touch area past its box`, async () => {
      await page.viewport(width, height);
      try {
        const {rows} = await render('lea');
        let actions = 0;
        for (const one of rows()) {
          const responsible = one.querySelector('[data-label="Responsible"]') as HTMLElement | null;
          if (!responsible) continue;
          const edge = Math.round((responsible.querySelector('.holder') as HTMLElement).getBoundingClientRect().left);
          for (const action of responsible.querySelectorAll<HTMLElement>('.values > .btn:not(.icon)')) {
            action.scrollIntoView({block: 'center'});
            const text = document.createTreeWalker(action, NodeFilter.SHOW_TEXT).nextNode()!;
            const range = document.createRange();
            range.selectNodeContents(text);
            const label = range.getBoundingClientRect();
            // Only an action that starts a line: none of its cell's values sits before it on that line.
            const box = action.getBoundingClientRect();
            const before = [...action.parentElement!.children].slice(0, [...action.parentElement!.children].indexOf(action));
            if (before.some((one) => Math.abs(one.getBoundingClientRect().top - box.top) < box.height / 2)) continue;
            // Its label starts where the avatars and the chips start, give or take its 1 px border.
            expect(Math.round(label.left) - edge, action.textContent?.trim()).toBeLessThanOrEqual(1);
            // A touch a few pixels above or below its box still lands on it.
            const above = document.elementFromPoint(label.left + label.width / 2, box.top - 3);
            const below = document.elementFromPoint(label.left + label.width / 2, box.bottom + 3);
            expect(action.contains(above) && action.contains(below), action.textContent?.trim()).toBe(true);
            actions++;
          }
        }
        expect(actions).toBeGreaterThan(0);
      } finally {
        await page.viewport(1440, 900);
      }
    });
  }

  it('lines each caption up with the first line of its values on a phone, where every value line is 24 px', async () => {
    await page.viewport(390, 844);
    try {
      const {fixture, rows} = await render('lea');
      // The page's width on a 390 px phone, inside its 16 px margins.
      (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:358px';
      await fixture.whenStable();
      const firstLine = (cell: HTMLElement) => cell.getBoundingClientRect().top;
      let lines = 0;
      for (const one of rows()) {
        const title = one.querySelector('.row-link')?.textContent?.trim() ?? '';
        const responsible = one.querySelector('[data-label="Responsible"]') as HTMLElement | null;
        if (!responsible) continue;
        one.scrollIntoView({block: 'center'});
        const caption = getComputedStyle(responsible, '::before');
        const holder = (responsible.querySelector('.holder') as HTMLElement).getBoundingClientRect();
        // The caption takes the first line's box, at the top of the cell, however many lines the values wrap to.
        // Chromium writes flex-start as flow-start.
        expect(['flex-start', 'flow-start', 'start'], title).toContain(caption.alignSelf);
        expect(parseFloat(caption.height), title).toBe(24);
        expect(holder.height, title).toBe(24);
        expect(Math.round(holder.top), title).toBe(Math.round(firstLine(responsible)));
        // Its buttons and link keep a 24 px box, and a touch still lands on them a few pixels past it.
        for (const control of responsible.querySelectorAll<HTMLElement>('.values > .btn, .holder > .btn')) {
          control.scrollIntoView({block: 'center'});
          const box = control.getBoundingClientRect();
          expect(box.height, `${title}: ${control.textContent?.trim() || control.getAttribute('aria-label')}`).toBe(24);
          const above = document.elementFromPoint(box.left + box.width / 2, box.top - 3);
          const below = document.elementFromPoint(box.left + box.width / 2, box.bottom + 3);
          expect(control.contains(above) && control.contains(below), `${title}: ${control.textContent?.trim() || control.getAttribute('aria-label')}`).toBe(true);
          lines++;
        }
        // A one-line value centers on its caption's line: Accountable reads beside its caption.
        const accountable = one.querySelector('[data-label="Accountable"]') as HTMLElement;
        const name = (accountable.querySelector('.trunc') as HTMLElement).getBoundingClientRect();
        expect(Math.round(name.top + name.height / 2), title).toBe(Math.round(firstLine(accountable) + 12));
      }
      expect(lines).toBeGreaterThan(3);
    } finally {
      await page.viewport(1440, 900);
    }
  });

  it('shows every work name whole at 1440 px on at most two lines, with Responsible and Accountable whole beside it (D853)', async () => {
    const {fixture, rows} = await render('lea');
    // The page's width at 1440 px, beside the 240 px sidebar and inside the 32 px margins.
    (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:1136px';
    await fixture.whenStable();
    const names = rows().map((one) => one.querySelector('.row-link .trunc') as HTMLElement);
    // Cut neither by the link around the name nor by the name's own two lines.
    const cutOff = (name: HTMLElement) => [name, name.closest('.row-link') as HTMLElement].some((box) => box.scrollWidth > box.clientWidth) || name.scrollHeight > name.clientHeight + 1;
    const cut = names.filter(cutOff).map((name) => name.textContent?.trim());
    expect(cut).toEqual([]);
    // A long name wraps under itself instead of being cut, and never past two lines.
    const lines = (name: HTMLElement) => Math.round(name.getBoundingClientRect().height / parseFloat(getComputedStyle(name).lineHeight));
    expect(Math.max(...names.map(lines))).toBe(2);
    const accountable = [...(fixture.nativeElement as HTMLElement).querySelectorAll('.units [data-label="Accountable"] .trunc')] as HTMLElement[];
    expect(accountable.filter((value) => value.scrollWidth > value.clientWidth).map((value) => value.textContent?.trim())).toEqual([]);
    const responsible = [...(fixture.nativeElement as HTMLElement).querySelectorAll('.units [data-label="Responsible"] .trunc')] as HTMLElement[];
    expect(responsible.filter((value) => value.scrollWidth > value.clientWidth).map((value) => value.textContent?.trim())).toEqual([]);
    // A person with their agent stays on one line beside their mark.
    for (const values of [...(fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.units [data-label="Responsible"] .values')]) {
      const mark = values.querySelector('bt-avatar, bt-agent-mark, bt-team-mark');
      const name = values.querySelector('.trunc');
      if (mark && name) expect(Math.abs(name.getBoundingClientRect().top - mark.getBoundingClientRect().top), name.textContent ?? '').toBeLessThan(12);
    }
    // Every column says what it is: no caption is cut, Accountable included.
    const captions = [...(fixture.nativeElement as HTMLElement).querySelectorAll('.units .row-head > span')] as HTMLElement[];
    expect(captions.filter((caption) => caption.scrollWidth > caption.clientWidth).map((caption) => caption.textContent?.trim())).toEqual([]);
  });

  it('shows a work or step name whole on a phone, on two lines, with its state and More beside the first', async () => {
    await page.viewport(390, 844);
    try {
      const {fixture, row} = await render('lea');
      // The page's width on a 390 px phone, inside its 16 px margins.
      (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:358px';
      await fixture.whenStable();
      for (const title of ['EU fee benchmarks', 'Draft the summary']) {
        const one = row(title);
        const name = one.querySelector('.row-link') as HTMLElement;
        expect(name.scrollWidth, title).toBeLessThanOrEqual(name.clientWidth);
        expect(name.scrollHeight, title).toBeLessThanOrEqual(name.clientHeight);
        // The first line's middle is where the state chip and More have theirs.
        const firstLine = name.getBoundingClientRect().top + 10;
        const middle = (element: Element) => {
          const box = element.getBoundingClientRect();
          return box.top + box.height / 2;
        };
        expect(Math.round(middle(one.querySelector('bt-state-chip')!)), title).toBe(Math.round(firstLine));
        expect(Math.round(middle(one.querySelector('.cell.end .btn')!)), title).toBe(Math.round(firstLine));
      }
    } finally {
      await page.viewport(1440, 900);
    }
  });

  it('beside an open sheet gives the work the people card’s room, and lays its rows out as on a phone when it is narrow', async () => {
    const {fixture, element, row, again} = await render('lea');
    // The page's width beside a sheet at about 1100 px: under 40rem for the work card once the people card goes.
    (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:600px';
    (row('EU fee benchmarks').querySelector('.row-link') as HTMLButtonElement).click();
    await again();
    expect((element.querySelector('.people-load') as HTMLElement).checkVisibility()).toBe(false);
    expect(getComputedStyle(element.querySelector('.units .row-head') as HTMLElement).display).toBe('none');
    const one = row('Fee cap tests for DE and NL');
    const title = one.querySelector('.row-link') as HTMLElement;
    const responsible = one.querySelector('[data-label="Responsible"]') as HTMLElement;
    // Title on the first line, Responsible under it with its caption, and nothing cut to a few letters.
    expect(responsible.getBoundingClientRect().top).toBeGreaterThanOrEqual(title.getBoundingClientRect().bottom - 1);
    expect(title.scrollWidth).toBeLessThanOrEqual(title.clientWidth);
    expect(title.scrollHeight).toBeLessThanOrEqual(title.clientHeight);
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

  it('names the work on the row whose Take it was pressed only, while baton takes it', async () => {
    const {row} = await render('ben');
    const pick = (title: string) => row(title).querySelector('.pick-btn') as HTMLButtonElement;
    pick('4 Recommendation').click();
    // The take waits for baton's answer: the page renders it at work.
    for (let frame = 0; frame < 3; frame++) await new Promise((resolve) => setTimeout(resolve));
    expect([pick('4 Recommendation'), pick('Draft the summary')].map((one) => [visibleText(one), one.getAttribute('aria-busy')])).toEqual([
      ['Taking it…', 'true'],
      ['Ask to take it', null],
    ]);
    // Its hidden title stays, so a screen reader hears which row works.
    expect(spokenText(pick('4 Recommendation'))).toMatch(/^Taking it… ?: 4 Recommendation$/);
  });

  it('keeps each pressed row at work until its own answer, and a second press on it sends nothing', async () => {
    const {row} = await render('ben');
    const pick = (title: string) => row(title).querySelector('.pick-btn') as HTMLButtonElement;
    const frames = async () => {
      for (let frame = 0; frame < 3; frame++) await new Promise((resolve) => setTimeout(resolve));
    };
    pick('Draft the summary').click();
    pick('4 Recommendation').click();
    await frames();
    expect([pick('Draft the summary'), pick('4 Recommendation')].map((one) => [visibleText(one), one.getAttribute('aria-busy')])).toEqual([
      ['Asking…', 'true'],
      ['Taking it…', 'true'],
    ]);
    // baton answers the first; the second is still on its way.
    const [first] = http().match((request) => request.method === 'POST' && request.url === '/v1/runs/run_bench/steps/stp_7:take');
    first!.flush({outcome: 'taken', unit: work().units[1], request: null, decider: null, passed_over: [], warnings: []});
    await frames();
    expect([visibleText(pick('4 Recommendation')), pick('4 Recommendation').getAttribute('aria-busy')]).toEqual(['Taking it…', 'true']);
    pick('4 Recommendation').click();
    await frames();
    expect(http().match((request) => request.method === 'POST' && request.url === '/v1/items/DOC-rec:take')).toHaveLength(1);
  });

  it('offers Give to… on every row the owner may change, whoever holds it, as the board does on every card', async () => {
    const {row} = await render('lea');
    for (const title of ['EU fee benchmarks', 'Draft the summary', 'Source review for FR fees', '4 Recommendation', 'Fee elasticity by segment', 'Fee cap tests for DE and NL']) {
      expect(row(title).querySelector(`button[aria-label="Give ${title} to…"]`), title).not.toBeNull();
    }
  });

  it('opens the board’s Give to… dialog from the plan, with the project’s people and teams', async () => {
    const {element, row, again} = await render('lea');
    (row('Fee cap tests').querySelector('button[aria-label="Give Fee cap tests for DE and NL to…"]') as HTMLButtonElement).click();
    await again();
    const dialog = element.querySelector('bt-give-dialog dialog') as HTMLDialogElement;
    const choices = [...dialog.querySelectorAll('label')].map((label) => visibleText(label as HTMLElement).replace(/^[A-Z]{2} /, ''));
    // A contributor with nothing open, the reader marked, and the team with the work in its lane, as on the board.
    expect(choices.some((one) => one.startsWith('Tom Nguyen') && one.includes('nothing open'))).toBe(true);
    expect(choices.some((one) => one.startsWith('Lea Park (you)') && one.includes('4 of 5 open'))).toBe(true);
    expect(choices.some((one) => one.startsWith('Payments team') && one.includes('1 open in its lane'))).toBe(true);
  });

  it('names the four roles in a unit’s sheet as the item does, in plain words', async () => {
    const {element, row, again} = await render('lea');
    (row('Draft the summary').querySelector('.row-link') as HTMLButtonElement).click();
    await again();
    const sheet = element.querySelector('bt-sheet') as HTMLElement;
    expect([...sheet.querySelectorAll('bt-raci .raci > span')].map((chip) => chip.textContent)).toEqual(['Does it', 'Answers for it', 'Asked', 'Told']);
    expect(visibleText(sheet.querySelector('.raci-note') as HTMLElement)).toBe('Asked hear when it starts; told hear when it changes. Approval follows the item’s type, not these roles.');
    // Every empty role says Nobody the same way: muted ink, regular weight (DESIGN.md).
    const nobody = [...sheet.querySelectorAll('.raci-row .who .name')].filter((name) => name.textContent?.trim() === 'Nobody') as HTMLElement[];
    expect(nobody.length).toBeGreaterThan(1);
    expect(new Set(nobody.map((name) => `${getComputedStyle(name).color}|${getComputedStyle(name).fontWeight}`)).size).toBe(1);
    expect(nobody.every((name) => name.classList.contains('muted'))).toBe(true);
  });

  it('ends every role’s action at the sheet’s inner edge: Give to…, Change… and Add… on one line of ends', async () => {
    const {element, row, again} = await render('lea');
    (row('Draft the summary').querySelector('.row-link') as HTMLButtonElement).click();
    await again();
    const sheet = element.querySelector('bt-sheet') as HTMLElement;
    const actions = [...sheet.querySelectorAll('.raci-row > button, .raci-row > bt-assignee-picker > button')] as HTMLButtonElement[];
    expect(actions.map((button) => visibleText(button))).toEqual(['Give to…', 'Change…', 'Add…', 'Add…']);
    // Where each visible label ends: its first text, measured, never the button's box.
    const labelEnd = (button: HTMLButtonElement) => {
      const walker = document.createTreeWalker(button, NodeFilter.SHOW_TEXT, {acceptNode: (node) => (node.parentElement?.closest('.vh') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT)});
      const range = document.createRange();
      range.selectNodeContents(walker.nextNode()!);
      return Math.round(range.getBoundingClientRect().right);
    };
    expect(new Set(actions.map(labelEnd)).size).toBe(1);
    expect(new Set(actions.map((button) => Math.round(button.getBoundingClientRect().right))).size).toBe(1);
  });

  it('offers Give to… in the More menu of work someone is doing, as the board does', async () => {
    const {element, row, again} = await render('lea');
    (row('EU fee benchmarks').querySelector('button[aria-label^="More for"]') as HTMLButtonElement).click();
    await again();
    const menu = element.querySelector('#wdw-menu') as HTMLElement;
    expect([...menu.querySelectorAll('button')].some((button) => button.textContent?.includes('Give to…'))).toBe(true);
    expect(menu.querySelector('.menu-note')).toBeNull();
  });

  it('gives nobody’s work with the board’s Give to… dialog, without a reason', async () => {
    const {element, row, fake, again} = await render('lea');
    (row('Draft the summary').querySelector('button[aria-label="Give Draft the summary to…"]') as HTMLButtonElement).click();
    await again();
    const dialog = element.querySelector('bt-give-dialog dialog') as HTMLDialogElement;
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1') as HTMLElement)).toBe('Give Draft the summary to…');
    const ben = [...dialog.querySelectorAll<HTMLInputElement>('input[type="radio"]')].find((radio) => radio.value === 'person:mbr_ben')!;
    ben.click();
    await again();
    (dialog.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await again();
    expect(fake.writes).toEqual([{url: '/v1/runs/run_bench/steps/stp_7:assign', body: {responsible: {member: 'mbr_ben'}, base_version: 3}}]);
  });

  it('opens a step’s sheet with Give to… for who does it, Can do for its capability, and the run at its step', async () => {
    const {element, row, again} = await render('lea');
    (row('Draft the summary').querySelector('.row-link') as HTMLButtonElement).click();
    await again();
    const sheet = element.querySelector('bt-sheet') as HTMLElement;
    const responsible = sheet.querySelector('.raci-row') as HTMLElement;
    expect(responsible.querySelector('bt-assignee-picker')).toBeNull();
    expect(visibleText(responsible.querySelector('button') as HTMLElement)).toBe('Give to…');
    expect([...sheet.querySelectorAll('.facts dt')].map((term) => visibleText(term as HTMLElement))).toContain('Can do');
    expect([...sheet.querySelectorAll('.facts dt')].map((term) => visibleText(term as HTMLElement))).not.toContain('Needs');
    const run = [...sheet.querySelectorAll<HTMLAnchorElement>('a')].find((link) => visibleText(link) === 'Open the run at step 7')!;
    expect(run.getAttribute('href')).toBe('/runs/run_bench?step=7');
  });

  it('says under Now the first thing a step still needs, to start or to close', async () => {
    const {element, row, again} = await render('lea');
    (row('Draft the summary').querySelector('.row-link') as HTMLButtonElement).click();
    await again();
    const now = element.querySelector('bt-sheet [aria-labelledby="wdw-now"] .facts') as HTMLElement;
    const terms = [...now.querySelectorAll('dt')].map((term) => visibleText(term as HTMLElement));
    expect(terms).toEqual(['State', 'Due', 'Can do', 'To start']);
    // A due date has no time zone: it reads as the day it names.
    expect(visibleText(now.querySelectorAll('dd')[1] as HTMLElement)).toBe('Jan 15');
    expect(visibleText(now.querySelectorAll('dd')[3] as HTMLElement)).toBe('A passed fact check of every finding, 1 of 3 passed');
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
  it('opens Give to… from a step’s More menu, the board’s dialog with the people who may take it', async () => {
    const {element, row, again} = await render('lea');
    (row('Fee cap tests').querySelector('button[aria-label^="More for"]') as HTMLButtonElement).click();
    await again();
    const menu = element.querySelector('#wdw-menu') as HTMLElement;
    expect([...menu.querySelectorAll('button')].some((button) => button.textContent?.includes('Reassign'))).toBe(false);
    [...menu.querySelectorAll<HTMLButtonElement>('button')].find((button) => button.textContent?.includes('Give to…'))!.click();
    await again();
    const dialog = element.querySelector('bt-give-dialog dialog') as HTMLDialogElement;
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1') as HTMLElement)).toBe('Give Fee cap tests for DE and NL to…');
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

  it('lines each caption up with the control beside it on a phone, where a control is 44 px tall', async () => {
    await page.viewport(390, 844);
    try {
      const {dialog} = await openDistribute({writes: [], distribution: 'fresh'});
      const cells = [...dialog.querySelectorAll<HTMLElement>('.preview .row-item [data-label="After"]')];
      expect(cells.length).toBe(2);
      for (const cell of cells) {
        const button = cell.querySelector('.pick-btn') as HTMLElement;
        expect(button.getBoundingClientRect().height).toBe(44);
        const caption = getComputedStyle(cell, '::before');
        // The caption's box starts at the cell's top: its middle is the middle of the control's line.
        const captionMiddle = cell.getBoundingClientRect().top + parseFloat(caption.height) / 2;
        const box = button.getBoundingClientRect();
        expect(Math.round(captionMiddle), visibleText(button)).toBe(Math.round(box.top + box.height / 2));
      }
    } finally {
      await page.viewport(1440, 900);
    }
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
