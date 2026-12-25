import {Component, signal, viewChild} from '@angular/core';
import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import {ToastOutlet, Toasts, type Claim, type Handoff, type InboxItem, type Request, type Session} from 'baton-ui';
import {ana, claim, expectNoAxeViolations, finding, holder, run, session, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {InboxDetail, type InboxSelection} from './inbox-detail';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const users = claim({id: 'clm_users', fencing_token: 70, resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**', source: 'src_payments'}});
const section = claim({
  id: 'clm_section',
  fencing_token: 71,
  enforcement: 'advisory',
  resource: {kind: 'doc_part', document: 'rollout.docx', part: {scheme: 'heading', path: ['Rollout', 'Plan']}, branches: '**'},
});
const handoff = (claims: Claim[]): Handoff => ({
  id: 'hof_rollout',
  project: 'prj_payments',
  sender: {member: ana, agent: null, device: null, session: {id: 'ses_ana_cc', host_kind: 'claude-code', started_at: '2026-12-21T08:00:00Z'}, trust: 'device_hook', at: '2026-12-21T09:00:00Z'},
  sender_kind: 'session',
  receiver: {kind: 'member', member: lea},
  state: 'acknowledged',
  claims,
  items: [],
  runs: [],
  context: {current_state: {text: 'Rollout plan drafted; the user lookup needs the new index.', author: ana}},
  evidence: [],
  expires_at: {at: '2026-12-22T01:00:00Z', seconds_remaining: 55_075},
  acknowledged_at: '2026-12-21T09:30:00Z',
  created_at: '2026-12-21T09:00:00Z',
  version: 2,
});
const claudeAi: Session = session({
  id: 'ses_lea_web',
  member: lea,
  host_kind: 'mcp:claude-ai',
  host_detected: 'declared',
  surface: 'claude.ai',
  agent: {id: 'agt_web', host_kind: 'mcp:claude-ai', label: 'Claude'},
  device: {name: 'Claude', kind: 'connector'},
  last_seen_at: '2026-12-21T09:42:00Z',
});

/** The handoff sender's session, ended: it runs nothing now. */
const ended: Session = session({id: 'ses_ana_cc', state: 'ended'});

@Component({imports: [InboxDetail, ToastOutlet], template: `<bt-inbox-detail [selection]="selection()" (answered)="answered.set($event)" /><bt-toasts />`})
class Host {
  readonly selection = signal<InboxSelection>({kind: 'sent-handoff', id: 'hof_rollout'});
  /** The detail, whose one heading the inbox's sheet shows as its title. */
  readonly detail = viewChild.required(InboxDetail);
  /** The toast of an answer the page moves on from (D167). */
  readonly answered = signal<string | null>(null);
}

async function serve(fixture: ComponentFixture<Host>, record: Handoff, sessions: Session[], posts: {url: string; body: unknown}[], sender: Session = ended): Promise<void> {
  for (let round = 0; round < 8; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const url = request.request.url;
      if (request.request.method === 'POST') posts.push({url, body: request.request.body});
      if (url === '/v1/handoffs/hof_rollout') request.flush(record);
      else if (url === '/v1/sessions') request.flush({items: sessions, next_cursor: null});
      else if (url === '/v1/sessions/ses_ana_cc') request.flush(sender);
      else if (url === '/v1/handoffs/hof_rollout:accept') request.flush({...record, state: 'accepted', claims_parked_until: '2026-12-21T17:42:05Z'});
      else if (url === '/v1/items/T-ihu5cyodam75') request.flush({id: 'T-ihu5cyodam75', title: 'Refunds API', type: 'task', project: {id: 'prj_payments', key: 'acme/payments'}});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(record: Handoff, sessions: Session[], sender: Session = ended) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const reader = TestBed.inject(ConsoleSession);
  const signedIn = reader.load();
  answer('/v1/me', me('member'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [project('acme/payments', 'Payments')], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(Host);
  const posts: {url: string; body: unknown}[] = [];
  await serve(fixture, record, sessions, posts, sender);
  return {fixture, element: fixture.nativeElement as HTMLElement, posts};
}

const takeItem: InboxItem = {id: 'inb_take', kind: 'request', ref: 'req_take', project: {id: 'prj_payments', key: 'acme/payments'}, summary: 'Asked to take Source review for FR fees', created_at: '2026-12-21T09:12:00Z', actions: ['open', 'accept', 'decline']};
const takeRequest = {
  id: 'req_take',
  kind: 'take',
  project: 'prj_payments',
  subject: 'item:RS-ii8w0b7qnv5c',
  from: {member: ana, agent: null, device: null, session: null, trust: 'console', at: '2026-12-21T09:12:00Z'},
  to: {member: lea, team: null, agent: null},
  text: {text: 'I have the FR sources open already from the benchmarks.', author: ana},
  due_at: '2026-12-22T09:12:00Z',
  state: 'open',
  created_at: '2026-12-21T09:12:00Z',
  version: 1,
  take: {unit: 'item:RS-ii8w0b7qnv5c', for: 'person', requester_load: {open: 4, capacity: 5}, decider_basis: 'plan_owner', passed_over: []},
} as unknown as Request;

/** Answers the take request's reads and records the posts. */
async function serveTake(fixture: ComponentFixture<Host>, posts: {url: string; body: unknown}[]): Promise<void> {
  for (let round = 0; round < 8; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const url = request.request.url;
      if (request.request.method === 'POST') posts.push({url, body: request.request.body});
      if (url === '/v1/requests/req_take') request.flush(takeRequest);
      else if (url === '/v1/items/RS-ii8w0b7qnv5c') request.flush({id: 'RS-ii8w0b7qnv5c', title: 'Source review for FR fees'});
      else if (url === '/v1/requests/req_take:answer') request.flush({...takeRequest, state: 'answered'});
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

const teamItem: InboxItem = {id: 'inb_team', kind: 'team_assignment', ref: 'T-ihu5d1prtl34', project: {id: 'prj_payments', key: 'acme/payments'}, summary: 'Partial refunds is assigned to the Payments team.', created_at: '2026-12-21T09:17:00Z', actions: ['open', 'take']};

async function serveTeam(fixture: ComponentFixture<Host>, posts: {url: string; body: unknown}[]): Promise<void> {
  for (let round = 0; round < 8; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const url = request.request.url;
      if (request.request.method === 'POST') posts.push({url, body: request.request.body});
      if (url === '/v1/items/T-ihu5d1prtl34') request.flush({id: 'T-ihu5d1prtl34', title: 'Partial refunds', type: 'feature', project: {id: 'prj_payments', key: 'acme/payments'}, due_date: '2027-01-12'});
      else if (url === '/v1/inbox/inb_team:take') request.flush({...teamItem, taken_by: {id: 'mbr_lea', display_name: 'Lea Park'}});
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

const lockItem: InboxItem = {id: 'inb_lock', kind: 'lock_expiring', ref: 'T-ihu5d1elast1', project: {id: 'prj_payments', key: 'acme/payments'}, summary: 'Your lock on T-ihu5d1elast1 ends in an hour', created_at: '2026-12-21T09:30:00Z', ends_at: '2026-12-21T17:00:00Z', actions: ['open', 'renew', 'done']};
const lockedWork = {
  id: 'T-ihu5d1elast1',
  title: 'Fee elasticity notes',
  type: 'research',
  state: 'in_progress',
  project: {id: 'prj_payments', key: 'acme/payments'},
  allowed_transitions: ['release', 'block', 'submit'],
  lock: {claim: 'clm_lea_elast', holder: {id: 'mbr_lea', display_name: 'Lea Park'}, last_renewed_at: '2026-12-20T10:42:05Z', renewed_by: 'action', lease_end: {at: '2026-12-21T17:00:00Z', seconds_remaining: 26275}},
};

async function serveLock(fixture: ComponentFixture<Host>, posts: {url: string; body: unknown}[]): Promise<void> {
  for (let round = 0; round < 8; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const url = request.request.url;
      if (request.request.method === 'POST') posts.push({url, body: request.request.body});
      if (url === '/v1/items/T-ihu5d1elast1' && request.request.method === 'GET') request.flush(lockedWork);
      else if (url === '/v1/items/T-ihu5d1elast1/lock:renew') request.flush({...lockedWork, lock: {...lockedWork.lock, last_renewed_at: '2026-12-21T09:42:05Z', lease_end: {at: '2026-12-22T09:42:05Z', seconds_remaining: 86400}}});
      else if (url === '/v1/items/T-ihu5d1elast1/transitions') request.flush({...lockedWork, state: 'ready', lock: null});
      else if (url === '/v1/inbox/inb_lock:done') request.flush({...lockItem, done_at: '2026-12-21T09:42:05Z'});
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function openLock(posts: {url: string; body: unknown}[]) {
  const {fixture} = await render(handoff([]), []);
  fixture.componentInstance.selection.set({kind: 'item', item: lockItem});
  await fixture.whenStable();
  await serveLock(fixture, posts);
  return {fixture, element: fixture.nativeElement as HTMLElement};
}

const button = (element: HTMLElement, name: string) => [...element.querySelectorAll('button')].find((one) => visibleText(one) === name) as HTMLButtonElement | undefined;

/** The notice that a lost device released claims a pending handoff carried, in the server's fixed words. */
const RELEASED: InboxItem = {id: 'inb_released', kind: 'notice', ref: 'hof_01jfb0q4z6x8n2m4k6h8g0f2h1', project: {id: 'prj_payments', key: 'acme/payments'}, summary: "7 claims left Ben Okafor's handoff because Ben Okafor's device ben-xps was reported lost: src/api/**, docs/refunds.md, docs/fees.md, src/ledger/**, src/payouts/** and 2 more", created_at: '2026-12-21T09:20:00Z', actions: ['open', 'done']};

describe('InboxDetail', () => {
  it('names the work a handoff carries as its card does, by its title, never its id first', async () => {
    const {element} = await render({...handoff([]), items: ['T-ihu5cyodam75', 'T-ihu5gone0001']}, []);
    const carried = [...element.querySelectorAll('.carries .work')];
    const link = carried[0].querySelector('a') as HTMLAnchorElement;
    expect(visibleText(link)).toBe('Refunds API');
    expect(link.getAttribute('href')).toBe('/items/T-ihu5cyodam75');
    expect(visibleText(carried[0].querySelector('.sub'))).toBe('Task · Payments');
    expect(element.querySelector('.carries')!.textContent).not.toContain('T-ihu5cyodam75');
    // Work the reader cannot read is named by its id, the one thing known about it.
    expect(visibleText(carried[1])).toBe('T-ihu5gone0001');
  });

  it('names a run a handoff carries by the goal its owner wrote, never by its progress line, and by its id once the sender no longer runs it', async () => {
    const sender = session({id: 'ses_ana_cc', state: 'active', run: {id: 'run_refunds', goal: 'Refunds split', headline: '0 of 0 steps'}});
    const {element} = await render({...handoff([]), runs: ['run_refunds', 'run_older']}, [], sender);
    const runs = [...element.querySelectorAll('.carries li')].map((line) => visibleText(line));
    expect(runs).toEqual(['Run “Refunds split”', 'Run “run_older”']);
  });

  it('asks the holder of a lock that ends to renew it or let it go, saying what happens otherwise and what else renews it', async () => {
    const {fixture, element} = await openLock([]);
    expect(fixture.componentInstance.detail().title()).toBe('Your lock on Fee elasticity notes ends at 18:00');
    const link = element.querySelector('.work a') as HTMLAnchorElement;
    expect(visibleText(link)).toBe('Fee elasticity notes');
    expect(link.getAttribute('href')).toBe('/items/T-ihu5d1elast1');
    expect(visibleText(element.querySelector('.lock-why'))).toBe('Nothing of yours touched it for 23 hours. Renew it to keep it yours; otherwise it goes back to Ready at 18:00 and someone else can start it.');
    expect(visibleText(element.querySelector('.lock-also'))).toBe('A comment, a save in its source, or any change of yours on it renews it too.');
    // Let it go and Renew, the one amber action last; no Mark done while the lock holds.
    expect([...element.querySelectorAll('.detail .actions .btn')].map((one) => visibleText(one))).toEqual(['Let it go', 'Renew']);
    expect(element.querySelector('.detail .actions .btn.primary')?.textContent?.trim()).toBe('Renew');
    await expectNoAxeViolations(element);
  });

  it('renews the lock and says until when it stays the reader’s', async () => {
    const posts: {url: string; body: unknown}[] = [];
    const {fixture, element} = await openLock(posts);
    button(element, 'Renew')!.click();
    await serveLock(fixture, posts);
    expect(posts.map((post) => post.url)).toEqual(['/v1/items/T-ihu5d1elast1/lock:renew']);
    expect(fixture.componentInstance.answered()).toBe('Renewed. Fee elasticity notes stays yours until Dec 22, 10:42.');
  });

  it('names the pressed answer’s work while baton renews, and holds Let it go until baton answers', async () => {
    const posts: {url: string; body: unknown}[] = [];
    const {fixture, element} = await openLock(posts);
    const [letGo, renew] = [...element.querySelectorAll<HTMLButtonElement>('.detail .actions .btn')];
    renew.click();
    // The renewal waits for baton's answer: the page renders it at work.
    for (let frame = 0; frame < 3; frame++) await new Promise((resolve) => setTimeout(resolve));
    const state = (one: HTMLButtonElement) => [visibleText(one), one.getAttribute('aria-busy'), one.disabled];
    expect([state(letGo), state(renew)]).toEqual([
      ['Let it go', null, true],
      ['Renewing…', 'true', false],
    ]);
    await serveLock(fixture, posts);
    expect(fixture.componentInstance.answered()).toBe('Renewed. Fee elasticity notes stays yours until Dec 22, 10:42.');
  });

  it('lets the lock go: the item goes back to Ready and the warning is done', async () => {
    const posts: {url: string; body: unknown}[] = [];
    const {fixture, element} = await openLock(posts);
    button(element, 'Let it go')!.click();
    await serveLock(fixture, posts);
    expect(posts).toEqual([
      {url: '/v1/items/T-ihu5d1elast1/transitions', body: {event: 'release'}},
      {url: '/v1/inbox/inb_lock:done', body: null},
    ]);
    expect(fixture.componentInstance.answered()).toBe('Let go. Fee elasticity notes is back in Ready for anyone to start.');
  });

  it('gives Renew and Let it go a key each: Renew again repeats its own key, and Let it go after it never reuses it', async () => {
    const sent: {url: string; key: string | null}[] = [];
    const {fixture} = await render(handoff([]), []);
    fixture.componentInstance.selection.set({kind: 'item', item: lockItem});
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    // baton does not answer the renewals, so the reader tries again, then lets the lock go instead.
    const serve = async () => {
      for (let round = 0; round < 8; round++) {
        for (const request of http().match(() => true) as TestRequest[]) {
          const url = request.request.url;
          if (request.request.method === 'POST') sent.push({url, key: request.request.headers.get('Idempotency-Key')});
          if (url === '/v1/items/T-ihu5d1elast1' && request.request.method === 'GET') request.flush(lockedWork);
          else if (url === '/v1/items/T-ihu5d1elast1/lock:renew') request.flush({type: 'https://baton.dev/problems/unavailable', title: 'Unavailable', status: 503}, {status: 503, statusText: 'Service Unavailable'});
          else if (url === '/v1/items/T-ihu5d1elast1/transitions') request.flush({...lockedWork, state: 'ready', lock: null});
          else if (url === '/v1/inbox/inb_lock:done') request.flush({...lockItem, done_at: '2026-12-21T09:42:05Z'});
          else request.flush({items: [], next_cursor: null});
        }
        await fixture.whenStable();
        await new Promise((resolve) => setTimeout(resolve));
      }
    };
    await serve();
    button(element, 'Renew')!.click();
    await serve();
    button(element, 'Renew')!.click();
    await serve();
    button(element, 'Let it go')!.click();
    await serve();
    const renewals = sent.filter((one) => one.url.endsWith('/lock:renew')).map((one) => one.key);
    const release = sent.find((one) => one.url.endsWith('/transitions'))!.key;
    expect(renewals.length).toBeGreaterThanOrEqual(2);
    expect(new Set(renewals).size).toBe(1);
    expect(release).not.toBe(renewals[0]);
  });

  it('shows a team assignment as the board card shows its item, never its id alone, and takes it by its title', async () => {
    const posts: {url: string; body: unknown}[] = [];
    const {fixture} = await render(handoff([]), []);
    fixture.componentInstance.selection.set({kind: 'item', item: teamItem});
    await fixture.whenStable();
    await serveTeam(fixture, posts);
    const element = fixture.nativeElement as HTMLElement;
    const work = element.querySelector('.work')!;
    const link = work.querySelector('a') as HTMLAnchorElement;
    expect(visibleText(link)).toBe('Partial refunds');
    expect(link.getAttribute('href')).toBe('/items/T-ihu5d1prtl34');
    expect(visibleText(work.querySelector('.sub'))).toBe('Feature · Payments · due Jan 12');
    expect(element.querySelector('code')).toBeNull();
    expect(element.textContent).not.toContain('T-ihu5d1prtl34');
    [...element.querySelectorAll('button')].find((button) => visibleText(button) === 'Take it')!.click();
    await serveTeam(fixture, posts);
    expect(posts.map((post) => post.url)).toEqual(['/v1/inbox/inb_team:take']);
    expect(fixture.componentInstance.answered()).toBe('You took Partial refunds; the others see it as taken.');
  });

  it('shows a request to take work with the asker’s load and why the reader decides, and accepts it, moving on', async () => {
    const {fixture} = await render(handoff([users]), []);
    fixture.componentInstance.selection.set({kind: 'item', item: takeItem});
    const posts: {url: string; body: unknown}[] = [];
    await serveTake(fixture, posts);
    const element = fixture.nativeElement as HTMLElement;
    expect(fixture.componentInstance.detail().title()).toBe('Ana Ruiz asks to take Source review for FR fees');
    const facts = [...element.querySelectorAll('.facts dt, .facts dd')].map((cell) => visibleText(cell));
    expect(facts).toEqual(['The work', 'Source review for FR fees', 'Ana’s load', '4 of 5 open, 5 after this', 'Who decides', 'You own its plan']);
    expect(element.querySelector('.facts a')?.getAttribute('href')).toBe('/items/RS-ii8w0b7qnv5c');
    expect([...element.querySelectorAll('.detail .actions button')].map((button) => visibleText(button))).toEqual(['Decline…', 'Accept']);
    await expectNoAxeViolations(element.querySelector('bt-inbox-detail')!);
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('.detail .actions button')].find((button) => visibleText(button) === 'Accept')!);
    await serveTake(fixture, posts);
    expect(posts.find((post) => post.url === '/v1/requests/req_take:answer')?.body).toEqual({accept: true});
    // It waited for the reader, so the page shows the toast and opens the next waiting item (D167).
    expect(fixture.componentInstance.answered()).toBe('Accepted. Ana Ruiz is responsible for Source review for FR fees; Ana is told, with the request as the reason.');
    expect(TestBed.inject(Toasts).message()).toBeNull();
  });

  it('hands a claim over to the person who asked for it without naming the session that holds it, which baton refuses from the console', async () => {
    const cara = {id: 'mbr_cara', display_name: 'Cara Diaz'};
    const exportClaim = claim({id: 'clm_export', fencing_token: 80, resource: {kind: 'path', patterns: ['src/ledger/export.py'], branches: '**', source: 'src_payments'}, holder: holder(lea, {session: {id: 'ses_lea_cc', host_kind: 'claude-code', started_at: '2026-12-21T08:00:00Z', state: 'active'}})});
    const asks = {
      id: 'req_export',
      kind: 'handoff',
      project: 'prj_payments',
      subject: 'claim:clm_export',
      from: {member: cara, agent: null, device: null, session: null, trust: 'console', at: '2026-12-21T09:12:00Z'},
      to: {member: lea, team: null, agent: null},
      text: {text: 'I need the export for the month-end run.', author: cara},
      due_at: '2026-12-22T09:12:00Z',
      state: 'open',
      created_at: '2026-12-21T09:12:00Z',
      version: 1,
    } as unknown as Request;
    const {fixture} = await render(handoff([users]), []);
    fixture.componentInstance.selection.set({kind: 'item', item: {id: 'inb_export', kind: 'request', ref: 'req_export', project: {id: 'prj_payments', key: 'acme/payments'}, summary: 'Cara Diaz asks for src/ledger/export.py', created_at: '2026-12-21T09:12:00Z', actions: ['open', 'accept', 'decline']}});
    const posts: {url: string; body: unknown}[] = [];
    const serveExport = async () => {
      for (let round = 0; round < 8; round++) {
        for (const request of http().match(() => true) as TestRequest[]) {
          const url = request.request.url;
          if (request.request.method === 'POST') posts.push({url, body: request.request.body});
          if (url === '/v1/requests/req_export') request.flush(asks);
          else if (url === '/v1/claims/clm_export') request.flush(exportClaim);
          else if (url === '/v1/handoffs') request.flush({...handoff([exportClaim]), id: 'hof_export', state: 'proposed'});
          else if (url === '/v1/projects/prj_payments/policy') request.flush({effective: {handoff_window_hours: 16}});
          else request.flush({items: [], next_cursor: null});
        }
        await fixture.whenStable();
        await new Promise((resolve) => setTimeout(resolve));
      }
    };
    await serveExport();
    const element = fixture.nativeElement as HTMLElement;
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('.detail .actions button')].find((button) => visibleText(button) === 'Hand it over…')!);
    await fixture.whenStable();
    await userEvent.click(element.querySelector<HTMLButtonElement>('bt-reason-dialog dialog[open] button[type=submit]')!);
    await serveExport();
    expect(posts.find((post) => post.url === '/v1/handoffs')?.body).toEqual({receiver: {kind: 'member', member: 'mbr_cara'}, project: 'prj_payments', claims: [{claim: 'clm_export', fencing_token: 80}], context: {}});
  });

  it('names the section asked for, then its document, in the request’s heading, its dialogs and its toast', async () => {
    const cara = {id: 'mbr_cara', display_name: 'Cara Diaz'};
    const fees = claim({
      id: 'clm_fees',
      fencing_token: 81,
      enforcement: 'advisory',
      resource: {kind: 'doc_part', document: 'EU fee report.docx', part: {scheme: 'heading', path: ['3 Fees by country']}, branches: '**'},
      holder: holder(lea, {session: {id: 'ses_lea_cc', host_kind: 'claude-code', started_at: '2026-12-21T08:00:00Z', state: 'active'}}),
    });
    const asks = {
      id: 'req_fees',
      kind: 'handoff',
      project: 'prj_payments',
      subject: 'claim:clm_fees',
      from: {member: cara, agent: null, device: null, session: null, trust: 'console', at: '2026-12-21T09:12:00Z'},
      to: {member: lea, team: null, agent: null},
      text: {text: 'I am writing the country table next.', author: cara},
      due_at: '2026-12-22T09:12:00Z',
      state: 'open',
      created_at: '2026-12-21T09:12:00Z',
      version: 1,
    } as unknown as Request;
    const {fixture} = await render(handoff([users]), []);
    fixture.componentInstance.selection.set({kind: 'item', item: {id: 'inb_fees', kind: 'request', ref: 'req_fees', project: {id: 'prj_payments', key: 'acme/payments'}, summary: 'Cara Diaz asks for 3 Fees by country', created_at: '2026-12-21T09:12:00Z', actions: ['open', 'accept', 'decline']}});
    const serveFees = async () => {
      for (let round = 0; round < 8; round++) {
        for (const request of http().match(() => true) as TestRequest[]) {
          const url = request.request.url;
          if (url === '/v1/requests/req_fees') request.flush(asks);
          else if (url === '/v1/claims/clm_fees') request.flush(fees);
          else if (url === '/v1/handoffs') request.flush({...handoff([fees]), id: 'hof_fees', state: 'proposed'});
          else if (url === '/v1/projects/prj_payments/policy') request.flush({effective: {handoff_window_hours: 16}});
          else request.flush({items: [], next_cursor: null});
        }
        await fixture.whenStable();
        await new Promise((resolve) => setTimeout(resolve));
      }
    };
    await serveFees();
    const element = fixture.nativeElement as HTMLElement;
    const action = (name: string) => [...element.querySelectorAll<HTMLButtonElement>('.detail .actions button')].find((button) => visibleText(button) === name)!;
    expect(fixture.componentInstance.detail().title()).toBe('Cara Diaz asks for 3 Fees by country in EU fee report.docx');
    await userEvent.click(action('Decline…'));
    await fixture.whenStable();
    const declining = element.querySelector('bt-reason-dialog dialog[open]') as HTMLDialogElement;
    expect(visibleText(declining.querySelector('.consequences li'))).toBe('You keep 3 Fees by country in EU fee report.docx. Cara sees your reason in the inbox.');
    await userEvent.click([...declining.querySelectorAll('button')].find((button) => visibleText(button) === 'Keep it open')!);
    await fixture.whenStable();
    await userEvent.click(action('Hand it over…'));
    await fixture.whenStable();
    const handing = element.querySelector('bt-reason-dialog dialog[open]') as HTMLDialogElement;
    expect(visibleText(handing.querySelector('h1'))).toBe('Hand 3 Fees by country in EU fee report.docx to Cara Diaz?');
    expect(visibleText(handing.querySelector('.consequences li'))).toMatch(/^Cara Diaz gets 3 Fees by country in EU fee report\.docx when Cara accepts\./);
    await userEvent.click(handing.querySelector<HTMLButtonElement>('button[type=submit]')!);
    await serveFees();
    expect(fixture.componentInstance.answered()).toBe('Handed over. Cara Diaz gets 3 Fees by country in EU fee report.docx when Cara accepts.');
  });

  it('opens a plan’s approval, which baton sends as an approval naming its request, as that request with the command that approves the plan', async () => {
    const asks = {
      id: 'req_plan_v5',
      kind: 'approval',
      project: 'prj_payments',
      subject: 'plan:P-ii8hmdz02jjq@5',
      run: null,
      from: {member: ana, agent: null, device: null, session: null, trust: 'console', at: '2026-12-21T08:10:00Z'},
      to: {member: lea, team: null, agent: null},
      text: {text: 'Version 5 adds partial refunds. Could you approve it before Ben’s review?', author: ana},
      due_at: '2026-12-23T16:00:00Z',
      state: 'open',
      created_at: '2026-12-21T08:10:00Z',
      version: 1,
    } as unknown as Request;
    const {fixture} = await render(handoff([]), []);
    fixture.componentInstance.selection.set({kind: 'item', item: {id: 'inb_plan', kind: 'approval', ref: 'req_plan_v5', project: {id: 'prj_payments', key: 'acme/payments'}, summary: 'Version 5 of Refunds redesign', created_at: '2026-12-21T08:10:00Z', actions: ['open', 'decline']}});
    const asked: string[] = [];
    for (let round = 0; round < 8; round++) {
      for (const request of http().match(() => true) as TestRequest[]) {
        asked.push(request.request.url);
        if (request.request.url === '/v1/requests/req_plan_v5') request.flush(asks);
        else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
      }
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('.detail bt-banner'))).toContain('The console does not approve plans yet.');
    expect(visibleText(element.querySelector('.detail bt-command code'))).toBe('baton plan approve P-ii8hmdz02jjq --version 5');
    expect(asked).not.toContain('/v1/results/req_plan_v5');
  });

  it('splits a mixed handoff when only a chat is live, and accepts it without naming a session', async () => {
    const record = handoff([users, section]);
    const {fixture, element, posts} = await render(record, [claudeAi]);
    const pick = element.querySelector('fieldset')!;
    const checked = pick.querySelector<HTMLInputElement>('input:checked')!;
    expect(visibleText(checked.closest('label'))).toContain('Split them: code waits for your next coding session, the section goes to this chat');
    expect(visibleText(element.querySelector('.outcome'))).toBe(
      'When you accept, your Claude chat holds Rollout/Plan in rollout.docx with a new token, and baton parks src/api/users.py for your next coding session in Payments until 18:42. Others see it as parked for you.',
    );
    await expectNoAxeViolations(element);
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Accept handoff')!);
    await serve(fixture, record, [claudeAi], posts);
    expect(posts.find((post) => post.url.endsWith(':accept'))?.body).toEqual({});
    expect(TestBed.inject(Toasts).message()?.text).toBe(
      'Accepted. Your Claude chat holds Rollout/Plan in rollout.docx; src/api/users.py is parked for your next coding session in Payments, until 18:42.',
    );
  });

  it('keeps an open dialog when the list hands over the same record again', async () => {
    const record = handoff([users, section]);
    const {fixture, element, posts} = await render(record, [claudeAi]);
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Decline…')!);
    const dialog = [...element.querySelectorAll('dialog')].find((one) => one.open)!;
    expect(visibleText(dialog.querySelector('h1'))).toBe('Decline Ana Ruiz’s handoff?');
    fixture.componentInstance.selection.set({kind: 'sent-handoff', id: 'hof_rollout'});
    await serve(fixture, record, [claudeAi], posts);
    expect(dialog.isConnected && dialog.open).toBe(true);
  });

  it('sends every claim to the chat when the reader picks it', async () => {
    const record = handoff([users, section]);
    const {fixture, element, posts} = await render(record, [claudeAi]);
    const chat = [...element.querySelectorAll<HTMLInputElement>('fieldset input')].find((input) => visibleText(input.closest('label')).startsWith('Claude in claude.ai'))!;
    await userEvent.click(chat);
    expect(visibleText(element.querySelector('.outcome'))).toContain('Its claim on src/api/users.py ends 10 minutes after its last call to baton, at 10:52 unless you use it again');
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Accept handoff')!);
    await serve(fixture, record, [claudeAi], posts);
    expect(posts.find((post) => post.url.endsWith(':accept'))?.body).toEqual({session: 'ses_lea_web'});
    expect(TestBed.inject(Toasts).message()?.text).toBe('Accepted. Your Claude chat holds src/api/users.py and Rollout/Plan in rollout.docx now.');
  });
});


describe('InboxDetail, an import placeholder to merge', () => {
  it('opens the placeholder’s row in People, where Merge… is, and offers no Mark done, which baton refuses for it', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me('admin'));
    await signedIn;
    const fixture = TestBed.createComponent(Host);
    const ask: InboxItem = {id: 'inb_placeholder', kind: 'notice', ref: 'placeholder:mbr_placeholder_ana', project: null, summary: 'A placeholder from an import waits to be merged', created_at: '2026-12-21T08:00:00Z', actions: ['open']};
    fixture.componentInstance.selection.set({kind: 'item', item: ask});
    for (let round = 0; round < 4; round++) {
      for (const request of http().match(() => true) as TestRequest[]) request.flush({items: [], next_cursor: null});
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
    const element = fixture.nativeElement as HTMLElement;
    const link = element.querySelector<HTMLAnchorElement>('.detail .actions a')!;
    expect(visibleText(link)).toBe('Open it in People');
    expect(link.getAttribute('href')).toBe('/org/people?placeholder=mbr_placeholder_ana');
    expect([...element.querySelectorAll('.detail .actions button')].map((button) => visibleText(button))).toEqual([]);
    await expectNoAxeViolations(element.querySelector('bt-inbox-detail')!);
  });
});

describe('InboxDetail, a notice about a handoff', () => {
  async function openNotice(item: InboxItem): Promise<HTMLElement> {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me('member'));
    await signedIn;
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.selection.set({kind: 'item', item});
    for (let round = 0; round < 4; round++) {
      for (const request of http().match(() => true) as TestRequest[]) request.flush({items: [], next_cursor: null});
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
    return fixture.nativeElement as HTMLElement;
  }

  it('offers Open the handoff on the notice that a handoff’s claims were released, linking to that handoff (AC-391, AC-405)', async () => {
    const element = await openNotice(RELEASED);
    const link = element.querySelector<HTMLAnchorElement>('.detail .actions a')!;
    expect(visibleText(link)).toBe('Open the handoff');
    expect(link.getAttribute('href')).toBe('/inbox/hof_01jfb0q4z6x8n2m4k6h8g0f2h1');
    await expectNoAxeViolations(element.querySelector('bt-inbox-detail')!);
  });

  it('offers Open the handoff on every notice about a handoff, the declined one too (console.md, Inbox)', async () => {
    const declined: InboxItem = {...RELEASED, id: 'inb_declined', ref: 'hof_01jfb0q4z6x8n2m4k6h8g0f2h2', summary: 'Your handoff was declined; the reason is on the handoff.'};
    const element = await openNotice(declined);
    const link = element.querySelector<HTMLAnchorElement>('.detail .actions a')!;
    expect(visibleText(link)).toBe('Open the handoff');
    expect(link.getAttribute('href')).toBe('/inbox/hof_01jfb0q4z6x8n2m4k6h8g0f2h2');
  });

  it('makes Open the handoff the sheet’s one primary action, with Mark done beside it as the default button', async () => {
    const element = await openNotice(RELEASED);
    const link = element.querySelector<HTMLAnchorElement>('.detail .actions a')!;
    const done = [...element.querySelectorAll<HTMLButtonElement>('.detail .actions button')].find((button) => visibleText(button) === 'Mark done')!;
    expect(link.classList).toContain('primary');
    expect(link.classList).not.toContain('quiet');
    expect(done.classList).not.toContain('primary');
    expect(element.querySelectorAll('.detail .btn.primary')).toHaveLength(1);
    // The primary action comes last, as Accept handoff does after Decline….
    expect([...element.querySelectorAll('.detail .actions .btn')].map((one) => visibleText(one))).toEqual(['Mark done', 'Open the handoff']);
  });
});

describe('InboxDetail, which notice link leads (console.md, Inbox)', () => {
  async function openNotice(item: InboxItem, role: 'admin' | 'member'): Promise<HTMLElement> {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me(role));
    await signedIn;
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.selection.set({kind: 'item', item});
    for (let round = 0; round < 4; round++) {
      for (const request of http().match(() => true) as TestRequest[]) request.flush({items: [], next_cursor: null});
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
    return fixture.nativeElement as HTMLElement;
  }
  const actions = (element: HTMLElement) => [...element.querySelectorAll<HTMLElement>('.detail .actions .btn')].map((one) => ({text: visibleText(one), primary: one.classList.contains('primary'), quiet: one.classList.contains('quiet')}));

  it('makes Open Agent lessons the sheet’s one action, primary, as baton keeps the notice until the lessons are confirmed', async () => {
    const lessons: InboxItem = {id: 'inb_eu_lessons', kind: 'notice', ref: 'lessons:prj_eu_fee_launch', project: {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'}, summary: 'Confirm 4 agent lessons for EU fee launch', created_at: '2026-12-21T08:00:00Z', actions: ['open']};
    const element = await openNotice(lessons, 'member');
    expect(actions(element)).toEqual([{text: 'Open Agent lessons', primary: true, quiet: false}]);
    await expectNoAxeViolations(element.querySelector('bt-inbox-detail')!);
  });

  it('makes Open it in People the sheet’s one action, primary, as baton keeps the notice until the placeholder is merged', async () => {
    const ask: InboxItem = {id: 'inb_placeholder', kind: 'notice', ref: 'placeholder:mbr_placeholder_ana', project: null, summary: 'A placeholder from an import waits to be merged', created_at: '2026-12-21T08:00:00Z', actions: ['open']};
    const element = await openNotice(ask, 'admin');
    expect(actions(element)).toEqual([{text: 'Open it in People', primary: true, quiet: false}]);
  });

  it('keeps a mention’s link quiet and first, with Mark done after it and no amber in the sheet', async () => {
    const mention: InboxItem = {id: 'inb_mention', kind: 'mention', ref: 'T-ihu5cyodam75#cmt_1', project: null, summary: 'Ben Okafor mentioned you on Partial refunds', created_at: '2026-12-21T08:00:00Z', actions: ['open', 'done']};
    const element = await openNotice(mention, 'member');
    expect(actions(element)).toEqual([
      {text: 'Open the item', primary: false, quiet: true},
      {text: 'Mark done', primary: false, quiet: false},
    ]);
  });
});

describe('InboxDetail, decisions and released claims', () => {
  const decisionItem: InboxItem = {id: 'inb_dec', kind: 'decision', ref: 'dec_01jfb0q4z6x8n2m4k6h8g0f2d4', summary: 'Which fee table goes in the report?', created_at: '2026-12-21T09:20:00Z', actions: ['open']};
  const ben = {id: 'mbr_ben', display_name: 'Ben Okafor'};

  it('says who wrote each option of a decision (R6.3)', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me('member'));
    await signedIn;
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.selection.set({kind: 'item', item: decisionItem});
    for (let round = 0; round < 6; round++) {
      for (const request of http().match(() => true) as TestRequest[]) {
        if (request.request.url === `/v1/decisions/${decisionItem.ref}`) {
          request.flush({
            id: decisionItem.ref,
            question: {text: 'Which fee table goes in the report?', author: ana},
            options: [
              {letter: 'A', text: 'The 2026 table from the regulator', author: ana},
              {letter: 'B', text: 'Our own survey of 40 acquirers', author: ben},
            ],
            recommended: 'A',
            mode: 'guided',
            state: 'open',
            automatic: false,
            created_at: '2026-12-21T09:20:00Z',
            version: 1,
          });
        } else request.flush({items: [], next_cursor: null});
      }
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
    const element = fixture.nativeElement as HTMLElement;
    expect([...element.querySelectorAll('.decide .option-by')].map((line) => visibleText(line))).toEqual(['Written by Ana Ruiz', 'Written by Ben Okafor']);
    // The letter and the option's words read apart: "A. The 2026 table…", not "A.The…".
    expect(visibleText(element.querySelector('.decide label'))).toMatch(/^A\. The 2026 table from the regulator/);
    await expectNoAxeViolations(element);
  });

  // AC-135 (the console's part): the decision names where it was asked, an initiative as an initiative
  it.each([
    ['its project', {project: 'prj_payments'}, null, 'Asked by Ana Ruiz in Payments · 10:20'],
    ['its project, for a run that waits on it', {project: 'prj_payments', run: 'run_01jfb0q4z6x8n2m4k6h8g0f2d4'}, null, 'Asked by Ana Ruiz in Payments · 10:20 · its run waits on it'],
    ['its initiative, by the name on its inbox item', {initiative: 'ini_refunds'}, {id: 'ini_refunds', slug: 'refunds-v2', name: 'Refunds v2'}, 'Asked by Ana Ruiz in the Refunds v2 initiative · 10:20'],
  ])('says the decision was asked in %s', async (_where, place, initiative, said) => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me('member'));
    await signedIn;
    const projects = TestBed.inject(Projects);
    const loaded = projects.load();
    answer('/v1/projects', {items: [project('acme/payments', 'Payments')], next_cursor: null});
    await loaded;
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.selection.set({kind: 'item', item: {...decisionItem, project: null, initiative}});
    for (let round = 0; round < 6; round++) {
      for (const request of http().match(() => true) as TestRequest[]) {
        if (request.request.url === `/v1/decisions/${decisionItem.ref}`) {
          request.flush({
            id: decisionItem.ref,
            run: null,
            project: null,
            initiative: null,
            ...place,
            question: {text: 'Which fee table goes in the report?', author: ana},
            options: [
              {letter: 'A', text: 'The 2026 table from the regulator', author: ana},
              {letter: 'B', text: 'Our own survey of 40 acquirers', author: ana},
            ],
            recommended: 'A',
            mode: 'guided',
            state: 'open',
            automatic: false,
            due_at: null,
            created_at: '2026-12-21T09:20:00Z',
            version: 1,
          });
        } else request.flush({items: [], next_cursor: null});
      }
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
    const line = (fixture.nativeElement as HTMLElement).querySelector('.detail > .sub') as HTMLElement;
    expect(visibleText(line)).toBe(said);
    // Names people gave read in their own direction.
    expect([...line.querySelectorAll('bdi')].map((name) => name.textContent)).toEqual(['Ana Ruiz', ...(initiative ? ['Refunds v2'] : ['Payments'])]);
  });

  it('says a viewer of the initiative’s projects cannot decide its decision, and how to get a role, when baton refuses', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me('member'));
    await signedIn;
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.selection.set({kind: 'item', item: {...decisionItem, project: null, initiative: {id: 'ini_refunds', slug: 'refunds-v2', name: 'Refunds v2'}}});
    const posts: string[] = [];
    const round = async () => {
      for (const request of http().match(() => true) as TestRequest[]) {
        if (request.request.method === 'POST') {
          posts.push(request.request.url);
          request.flush({type: 'https://baton.firefly.dev/problems/forbidden', title: 'Forbidden', status: 403, detail: 'You view this initiative’s projects, so you cannot change it.'}, {status: 403, statusText: 'Forbidden'});
        } else if (request.request.url === `/v1/decisions/${decisionItem.ref}`) {
          request.flush({
            id: decisionItem.ref,
            run: null,
            project: null,
            initiative: 'ini_refunds',
            question: {text: 'Keep the original currency on partial refunds?', author: ben},
            options: [
              {letter: 'A', text: 'Refund in the currency the customer paid in', author: ben},
              {letter: 'B', text: 'Refund in the account’s currency', author: ben},
            ],
            recommended: 'A',
            mode: 'guided',
            state: 'open',
            automatic: false,
            due_at: null,
            created_at: '2026-12-21T09:20:00Z',
            version: 1,
          });
        } else request.flush({items: [], next_cursor: null});
      }
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    };
    for (let at = 0; at < 6; at++) await round();
    const element = fixture.nativeElement as HTMLElement;
    const decide = [...element.querySelectorAll<HTMLButtonElement>('.decide button')].find((button) => visibleText(button) === 'Decide')!;
    decide.click();
    for (let at = 0; at < 4; at++) await round();
    expect(posts).toEqual([`/v1/decisions/${decisionItem.ref}:decide`]);
    expect(visibleText(element.querySelector('.decide .error-line'))).toBe('You view the projects of the Refunds v2 initiative, so you cannot decide this. A maintainer of one of them can give you a contributor role.');
    // The decision stays open, its button back to its name.
    expect(visibleText(decide)).toBe('Decide');
  });

  it('tells the receiver how many carried claims were released while the handoff waited (D356)', async () => {
    const released = claim({...section, id: 'clm_section', state: 'released'});
    const item: InboxItem = {id: 'inb_hof', kind: 'handoff', ref: 'hof_rollout', summary: 'Ana Ruiz hands you the rollout', created_at: '2026-12-21T09:00:00Z', actions: ['open', 'accept', 'decline']};
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me('member'));
    await signedIn;
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.selection.set({kind: 'item', item});
    await serve(fixture, handoff([users, released]), [], []);
    expect(visibleText((fixture.nativeElement as HTMLElement).querySelector('.released'))).toBe('1 of 2 claims released; the work and the context stay');
  });
});

describe('InboxDetail, a run step’s approval', () => {
  const stepItem: InboxItem = {
    id: 'inb_step8',
    kind: 'approval',
    ref: 'step:stp_01jfb0q4z6x8n2m4k6h8g0s008',
    project: {id: 'prj_eu', key: 'acme/eu-fee-launch'},
    summary: 'Approve step 8 of EU fee benchmarks: Review and approve',
    created_at: '2026-12-21T09:31:00Z',
    actions: ['open', 'approve', 'reject'],
    marks: [{mark: 'source_changed', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2de', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', title: 'DE fees'}}],
  };
  const stepRequest = {
    id: 'req_step8',
    kind: 'approval',
    project: 'prj_eu',
    subject: 'step:stp_01jfb0q4z6x8n2m4k6h8g0s008',
    run: 'run_01jfb0q4z6x8n2m4k6h8g0f2b1',
    from: {member: ana, agent: null, device: null, session: null, trust: 'system', at: '2026-12-21T09:31:00Z'},
    to: {member: lea},
    text: {text: 'Step 8 waits for your approval.', author: null},
    due_at: '2026-12-22T16:00:00Z',
    state: 'open',
    created_at: '2026-12-21T09:31:00Z',
    version: 1,
  } as unknown as Request;
  const benchmarks = run({
    approvals_missing: ['stp_01jfb0q4z6x8n2m4k6h8g0s008'],
    steps: run().steps.map((one) =>
      one.number === 8
        ? {...one, state: 'running' as const, results: ['res_01jfb0q4z6x8n2m4k6h8g0f2r6'], marks: stepItem.marks}
        : one.number === 6 || one.number === 7
          ? {...one, state: 'done' as const, marks: []}
          : one,
    ),
  });
  const reportV6 = {
    ...finding('res_01jfb0q4z6x8n2m4k6h8g0f2r6', 'x'),
    kind: 'report',
    details: {uri: 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx'},
    checks: [{id: 'chk_peer', result: 'res_01jfb0q4z6x8n2m4k6h8g0f2r6', kind: 'peer_review', outcome: 'passed', ran_by: {member: {id: 'mbr_ben', display_name: 'Ben Okafor'}, agent: {id: 'agt_ben_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}, device: null, session: null, trust: 'mcp_connector', at: '2026-12-21T09:30:00Z'}, ran_at: '2026-12-21T09:30:00Z'}],
  };

  async function renderStep(): Promise<ComponentFixture<Host>> {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const signedIn = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', me('member'));
    await signedIn;
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.selection.set({kind: 'item', item: stepItem});
    await fixture.whenStable();
    return fixture;
  }

  async function serveStep(fixture: ComponentFixture<Host>, posts: {url: string; body: unknown}[], open: Request[] = [stepRequest], served = benchmarks): Promise<void> {
    for (let round = 0; round < 8; round++) {
      for (const request of http().match(() => true) as TestRequest[]) {
        const url = request.request.url;
        if (request.request.method === 'POST') posts.push({url, body: request.request.body});
        if (url === '/v1/requests' && request.request.method === 'GET') request.flush({items: open, next_cursor: null});
        else if (url === '/v1/runs/run_01jfb0q4z6x8n2m4k6h8g0f2b1') request.flush(served);
        else if (url === '/v1/runs') request.flush({items: [served], next_cursor: null});
        else if (url === '/v1/results/res_01jfb0q4z6x8n2m4k6h8g0f2r6') request.flush(reportV6);
        else if (url === '/v1/playbooks') request.flush({items: [{ref: 'baton:playbook/market-research@1', namespace: 'baton', name: 'market-research', version: 1, title: 'Market and desk research', description: '', item_type: 'research', steps: 8, capabilities: []}], next_cursor: null});
        else if (url === '/v1/requests/req_step8:answer') request.flush({...stepRequest, state: 'answered'});
        // getRequest carries what the addressee wrote of the step's inputs; the list omits it.
        else if (url === '/v1/requests/req_step8' && request.request.method === 'GET') request.flush({...stepRequest, approver_inputs: {member: {id: 'mbr_lea', display_name: 'Lea Park'}, inputs: 4, wrote_count: 1, wrote: [{id: 'res_01jfb0q4z6x8n2m4k6h8g0f2n1', kind: 'finding', title: 'NL fees'}], produced: []}});
        else request.flush({items: [], next_cursor: null});
      }
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
  }

  it('says why a step no longer waits for the approval: another approval closed it, or the reader approved it from a chat (AC-278)', async () => {
    const approval = (member: {id: string; display_name: string}, trust: string, at: string) => ({id: `apr_${member.id}`, target_kind: 'step', target: 'stp_01jfb0q4z6x8n2m4k6h8g0s008', verdict: 'approved', evidence: [], approver: {member, agent: trust === 'mcp_connector' ? {id: 'agt_lea_claude', host_kind: 'mcp:claude-ai', label: 'Claude'} : null, device: null, session: null, trust, at}, self_approved_single_member: false, created_at: at});
    const closedBy = (one: ReturnType<typeof approval>) => run({steps: benchmarks.steps.map((step) => (step.number === 8 ? {...step, state: 'done' as const, ended_at: one.created_at, approvals: [one] as unknown as typeof step.approvals} : step))}) as typeof benchmarks;
    const banner = async (served: typeof benchmarks) => {
      TestBed.resetTestingModule();
      const fixture = await renderStep();
      await serveStep(fixture, [], [], served);
      return visibleText((fixture.nativeElement as HTMLElement).querySelector('bt-banner'));
    };
    expect(await banner(closedBy(approval({id: 'mbr_omar', display_name: 'Omar Haddad'}, 'console', '2026-12-21T14:58:00Z')))).toBe('Step 8 no longer waits for this approval: it closed with another approval at 15:58.');
    expect(await banner(closedBy(approval({id: 'mbr_lea', display_name: 'Lea Park'}, 'mcp_connector', '2026-12-21T14:52:00Z')))).toBe('You approved step 8 from your Claude chat at 15:52.');
  });

  it('opens as the step’s approval, never a result’s: the marks, then the evidence; approves through the request', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me('member'));
    await signedIn;
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.selection.set({kind: 'item', item: stepItem});
    const posts: {url: string; body: unknown}[] = [];
    await serveStep(fixture, posts);
    const element = fixture.nativeElement as HTMLElement;
    expect(fixture.componentInstance.detail().title()).toBe('Approve step 8 of EU fee benchmarks?');
    expect(visibleText(element.querySelector('bt-step-approval .sub'))).toBe('Review and approve · Market and desk research, version 1 · Open the run at step 8');
    const lines = ['.marks-banner', '.wrote', 'fieldset.evidence'].map((selector) => visibleText(element.querySelector(selector)));
    expect(lines).toEqual(['Uses 1 finding whose source changed: DE fees.', 'You wrote 1 of its 4 inputs: NL fees.', expect.stringContaining('Peer review of EU fee report.docx · Ben Okafor · Claude Cowork · passed')]);
    await expectNoAxeViolations(element.querySelector('bt-inbox-detail')!);
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('bt-step-approval .actions button')].find((button) => visibleText(button) === 'Approve')!);
    await serveStep(fixture, posts);
    expect(posts.find((post) => post.url === '/v1/requests/req_step8:answer')?.body).toEqual({approve: true, evidence: ['chk_peer']});
  });
});
