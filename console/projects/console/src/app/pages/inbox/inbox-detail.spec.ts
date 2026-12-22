import {Component, signal} from '@angular/core';
import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import {ToastOutlet, Toasts, type Claim, type Handoff, type InboxItem, type Request, type Session} from 'baton-ui';
import {ana, claim, expectNoAxeViolations, session, visibleText} from 'baton-ui/testing';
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
  sender: {member: ana, agent: null, device: null, session: {id: 'ses_ana_cc', host_kind: 'claude_code', started_at: '2026-12-21T08:00:00Z'}, trust: 'device_hook', at: '2026-12-21T09:00:00Z'},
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
  host_kind: 'claude',
  host_detected: 'claude.ai',
  agent: {id: 'agt_web', host_kind: 'claude', label: 'Claude'},
  device: {name: 'Claude', kind: 'connector'},
  last_seen_at: '2026-12-21T09:42:00Z',
});

@Component({imports: [InboxDetail, ToastOutlet], template: `<bt-inbox-detail [selection]="selection()" (answered)="answered.set($event)" /><bt-toasts />`})
class Host {
  readonly selection = signal<InboxSelection>({kind: 'sent-handoff', id: 'hof_rollout'});
  /** The toast of an answer the page moves on from (D167). */
  readonly answered = signal<string | null>(null);
}

async function serve(fixture: ComponentFixture<Host>, record: Handoff, sessions: Session[], posts: {url: string; body: unknown}[]): Promise<void> {
  for (let round = 0; round < 8; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const url = request.request.url;
      if (request.request.method === 'POST') posts.push({url, body: request.request.body});
      if (url === '/v1/handoffs/hof_rollout') request.flush(record);
      else if (url === '/v1/sessions') request.flush({items: sessions, next_cursor: null});
      else if (url === '/v1/sessions/ses_ana_cc') request.flush(session({id: 'ses_ana_cc', state: 'ended'}));
      else if (url === '/v1/handoffs/hof_rollout:accept') request.flush({...record, state: 'accepted', claims_parked_until: '2026-12-21T17:42:05Z'});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(record: Handoff, sessions: Session[]) {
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
  await serve(fixture, record, sessions, posts);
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

describe('InboxDetail', () => {
  it('shows a request to take work with the asker’s load and why the reader decides, and accepts it, moving on', async () => {
    const {fixture} = await render(handoff([users]), []);
    fixture.componentInstance.selection.set({kind: 'item', item: takeItem});
    const posts: {url: string; body: unknown}[] = [];
    await serveTake(fixture, posts);
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('#detail-title'))).toBe('Ana Ruiz asks to take Source review for FR fees');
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

  it('splits a mixed handoff when only a chat is live, and accepts it without naming a session', async () => {
    const record = handoff([users, section]);
    const {fixture, element, posts} = await render(record, [claudeAi]);
    const pick = element.querySelector('fieldset')!;
    const checked = pick.querySelector<HTMLInputElement>('input:checked')!;
    expect(visibleText(checked.closest('label'))).toContain('Split them: code waits for your next coding session, the section goes to this chat');
    expect(visibleText(element.querySelector('.outcome'))).toBe(
      'When you accept, your claude.ai chat holds Rollout/Plan in rollout.docx with a new token, and baton parks src/api/users.py for your next coding session in Payments until 18:42. Others see it as parked for you.',
    );
    await expectNoAxeViolations(element);
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Accept handoff')!);
    await serve(fixture, record, [claudeAi], posts);
    expect(posts.find((post) => post.url.endsWith(':accept'))?.body).toEqual({});
    expect(TestBed.inject(Toasts).message()?.text).toBe(
      'Accepted. Your claude.ai chat holds Rollout/Plan in rollout.docx; src/api/users.py is parked for your next coding session in Payments, until 18:42.',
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
    const chat = [...element.querySelectorAll<HTMLInputElement>('fieldset input')].find((input) => visibleText(input.closest('label')).startsWith('Claude (connector)'))!;
    await userEvent.click(chat);
    expect(visibleText(element.querySelector('.outcome'))).toContain('Its claim on src/api/users.py ends 10 minutes after its last call to baton, at 10:52 unless you use it again');
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Accept handoff')!);
    await serve(fixture, record, [claudeAi], posts);
    expect(posts.find((post) => post.url.endsWith(':accept'))?.body).toEqual({session: 'ses_lea_web'});
    expect(TestBed.inject(Toasts).message()?.text).toBe('Accepted. Your claude.ai chat holds src/api/users.py and Rollout/Plan in rollout.docx now.');
  });
});
