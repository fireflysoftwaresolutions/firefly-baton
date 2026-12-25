import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import type {Decision, Handoff, InboxItem, Lesson, Request} from 'baton-ui';
import {ana, claim, expectNoAxeViolations, run, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {InboxPage} from './inbox';

const cara = {id: 'mbr_cara', display_name: 'Cara Lind'};
const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const payments = {id: 'prj_payments', key: 'acme/payments'};
const item = (id: string, kind: InboxItem['kind'], ref: string, summary: string, created: string): InboxItem => ({id, kind, ref, project: payments, summary, created_at: created, actions: ['open']});
// listInbox's order: the newest first.
const items = [
  item('inb_handoff', 'handoff', 'hof_refunds', 'Ana Ruiz handed you “Refunds API” with 2 claims.', '2026-12-21T09:20:00Z'),
  item('inb_new', 'mention', 'T-1#cmt_2', 'Ben Okafor mentioned you in Refunds API.', '2026-12-21T09:10:00Z'),
  item('inb_request', 'request', 'req_export', 'Cara Lind asks you to hand over src/ledger/export.py.', '2026-12-21T09:00:00Z'),
  item('inb_old', 'mention', 'T-1#cmt_1', 'Ana Ruiz mentioned you in Refunds API.', '2026-12-20T09:00:00Z'),
];
const handoff = {id: 'hof_refunds', sender: {member: ana, agent: null, device: null, session: null, trust: 'device_hook', at: '2026-12-21T09:00:00Z'}, receiver: {kind: 'member', member: lea}, items: ['T-ihu5d1refund'], claims: [], expires_at: {at: '2026-12-22T01:00:00Z', seconds_remaining: 1}} as unknown as Handoff;
const exportClaim = claim({id: 'clm_lea_export', resource: {kind: 'path', patterns: ['src/ledger/export.py'], branches: '**', source: 'github.com/acme/payments'}});
const request = {id: 'req_export', kind: 'handoff', from: {member: cara}, to: {kind: 'member', member: lea}, due_at: '2026-12-21T11:00:00Z', subject: 'claim:clm_lea_export'} as unknown as Request;
// AC-355: Ana's inbox at 10:00, in listInbox's order (D196): Ben's wait, the handoff that ends at 11:00, the approval due at 12:00, the mention.
const feesHandoff = {...handoff, id: 'hof_fees', sender: {...handoff.sender, member: lea}, items: ['T-ihu5d1feesde'], expires_at: {at: '2026-12-21T10:00:00Z', seconds_remaining: 1}} as unknown as Handoff;
const germany = claim({id: 'clm_germany', resource: {kind: 'doc_part', document: 'EU fee study.docx', uri: 'https://acme.sharepoint.com/sites/pricing/EU fee study.docx', part: {scheme: 'heading', path: ['Market sizing', 'Germany'], label: 'Market sizing/Germany'}, branches: '**'}});
const benWaits = {id: 'req_germany', kind: 'handoff', from: {member: {id: 'mbr_ben', display_name: 'Ben Okafor'}}, to: {kind: 'member', member: ana}, due_at: '2026-12-21T12:30:00Z', subject: 'claim:clm_germany'} as unknown as Request;
/** Ana asks the reader to approve version 5 of a plan: baton sends it as an approval item naming this request. */
const planAsk = {id: 'req_plan_v5', kind: 'approval', from: {member: ana}, to: {kind: 'member', member: lea}, due_at: '2026-12-23T16:00:00Z', subject: 'plan:P-ii8hmdz02jjq@5'} as unknown as Request;
const decision = {id: 'dec_jpy', question: {text: 'Round JPY refunds up or down?', author: {id: 'mbr_ben', display_name: 'Ben Okafor'}}} as unknown as Decision;
/** Lessons that wait in Payments: one by Ben's agent, one by the reader's, then the import's (listLessons). */
const waitingLessons = [
  {id: 'L-ben1', recorded_by: 'mbr_ben', recorded_trust: 'mcp_device', author_label: 'Ben Okafor'},
  {id: 'L-lea1', recorded_by: 'mbr_lea', recorded_trust: 'mcp_connector', author_label: 'Lea Park'},
  {id: 'L-imp1', recorded_by: 'mbr_placeholder_ana', recorded_trust: 'imported', imported: true, author_label: 'ana@old-mac'},
] as unknown as Lesson[];

async function serve(fixture: ComponentFixture<InboxPage>, inbox: InboxItem[] | 'error', urls: string[] = []): Promise<void> {
  for (let round = 0; round < 8; round++) {
    for (const open of http().match(() => true) as TestRequest[]) {
      const url = open.request.url;
      urls.push(open.request.urlWithParams);
      if (url === '/v1/inbox' && inbox === 'error') open.flush({type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 503}, {status: 503, statusText: 'Unavailable'});
      else if (url === '/v1/inbox') open.flush({items: inbox, next_cursor: null});
      else if (url === '/v1/handoffs/hof_refunds') open.flush(handoff);
      else if (url === '/v1/requests/req_export') open.flush(request);
      else if (url === '/v1/requests/req_plan_v5') open.flush(planAsk);
      else if (url === '/v1/claims/clm_lea_export') open.flush(exportClaim);
      else if (url === '/v1/items/T-ihu5d1refund') open.flush({id: 'T-ihu5d1refund', title: 'Refunds API'});
      else if (url === '/v1/items/T-ihu5d1elast1') open.flush({id: 'T-ihu5d1elast1', title: 'Fee elasticity notes'});
      else if (url === '/v1/decisions/dec_jpy') open.flush(decision);
      else if (url === '/v1/handoffs/hof_fees') open.flush(feesHandoff);
      else if (url === '/v1/requests/req_germany') open.flush(benWaits);
      else if (url === '/v1/claims/clm_germany') open.flush(germany);
      else if (url === '/v1/items/T-ihu5d1feesde') open.flush({id: 'T-ihu5d1feesde', title: 'DE fee tables'});
      else if (url === '/v1/lessons' && open.request.params.get('recorded_trust') === 'imported') open.flush({items: waitingLessons.slice(2), next_cursor: null});
      else if (url === '/v1/lessons') open.flush({items: waitingLessons, next_cursor: null});
      else if (url === '/v1/runs') open.flush({items: [run()], next_cursor: null});
      else open.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(inbox: InboxItem[] | 'error', urls: string[] = []) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('member'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [project('acme/payments', 'Payments')], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(InboxPage);
  await serve(fixture, inbox, urls);
  return {fixture, element: fixture.nativeElement as HTMLElement};
}

describe('InboxPage', () => {
  it('answers with what ends first and lists waiting items before those for information, each newest first', async () => {
    const {element} = await render(items);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 things wait for you; Cara Lind’s request ends first, at 12:00');
    expect([...element.querySelectorAll('.card.list h2')].map((heading) => visibleText(heading))).toEqual(['Waiting for you', 'For your information']);
    // What each card asks of the reader: For your information leaves only through Mark done, never by being read.
    expect([...element.querySelectorAll('.card.list .meta')].map((meta) => visibleText(meta))).toEqual(['From every project, the newest on top', 'Nothing to answer; each stays until you mark it done']);
    const lists = [...element.querySelectorAll('.card.list .row-list')];
    expect([...lists[0].querySelectorAll('a')].map((link) => link.getAttribute('href'))).toEqual(['/inbox/inb_handoff', '/inbox/inb_request']);
    // Each title comes from its record, as Needs you words it, never the server's long summary.
    expect([...lists[0].querySelectorAll('a')].map((link) => visibleText(link))).toEqual(['Handoff from Ana Ruiz: Refunds API', 'Cara waits for src/ledger/export.py']);
    // Each row names its project after who sent it (D470).
    expect([...lists[0].querySelectorAll('.cell.quiet')].map((cell) => visibleText(cell))).toEqual(['Ana Ruiz, Handoff · Payments · expires Dec 22, 02:00', 'Cara Lind, Handoff request · Payments · due 12:00']);
    expect([...lists[1].querySelectorAll('.cell.quiet')].map((cell) => visibleText(cell))).toEqual(['Mention · Payments', 'Mention · Payments']);
    // The time column says when each came, so the newest-first order can be checked at a glance.
    expect([...lists[0].querySelectorAll('.cell.end')].map((cell) => visibleText(cell))).toEqual(['10:20', '10:00']);
    expect([...lists[1].querySelectorAll('a')].map((link) => link.getAttribute('href'))).toEqual(['/inbox/inb_new', '/inbox/inb_old']);
    await expectNoAxeViolations(element);
  });

  // AC-355 (in part: the order is listInbox's, and baton_inbox answers it from the server): the console keeps it
  it('lists who waits on the reader first, then what ends first, then the approval, and the mention under information', async () => {
    const ordered = [
      {...item('inb_wait', 'request', 'req_germany', 'Ben waits for Market sizing/Germany', '2026-12-21T08:30:00Z'), waiting_since: '2026-12-21T08:30:00Z', ends_at: '2026-12-21T12:30:00Z'},
      {...item('inb_fees', 'handoff', 'hof_fees', 'Lea Park handed you “DE fee tables” with 1 claim.', '2026-12-21T08:40:00Z'), ends_at: '2026-12-21T10:00:00Z'},
      {...item('inb_step8', 'approval', 'step:stp_01jfb0q4z6x8n2m4k6h8g0s008', 'Approve step 8 of EU fee benchmarks: Review and approve', '2026-12-21T08:20:00Z'), ends_at: '2026-12-21T11:00:00Z'},
      item('inb_mention', 'mention', 'T-1#cmt_3', 'Ben Okafor mentioned you in Refunds API.', '2026-12-21T08:50:00Z'),
    ] as InboxItem[];
    const {element} = await render(ordered);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('3 things wait for you; Ben has waited for Market sizing/Germany since 09:30');
    expect(visibleText(element.querySelector('[aria-labelledby="wait-t"] .meta'))).toBe('From every project: who waits on you now, then what ends first');
    const [waiting, information] = [...element.querySelectorAll('.card.list .row-list')];
    expect([...waiting.querySelectorAll('a.row-link')].map((link) => visibleText(link))).toEqual(['Ben waits for Market sizing/Germany', 'Handoff from Lea Park: DE fee tables', 'Approve step 8 of EU fee benchmarks: Review and approve']);
    expect([...waiting.querySelectorAll('.cell.quiet')].map((cell) => visibleText(cell))).toEqual([
      'Ben Okafor, Handoff request · Payments · due 13:30',
      'Lea Park, Handoff · Payments · expires 11:00',
      'Ana Ruiz, Approval of a step · Payments · due 12:00',
    ]);
    expect([...information.querySelectorAll('a.row-link')].map((link) => link.getAttribute('href'))).toEqual(['/inbox/inb_mention']);
  });

  it('lists a lock that ends under Waiting for you, by its item and when it ends, and counts it', async () => {
    const lock = {...item('inb_lock', 'lock_expiring', 'T-ihu5d1elast1', 'Your lock on T-ihu5d1elast1 ends in an hour', '2026-12-21T09:30:00Z'), ends_at: '2026-12-21T17:00:00Z', actions: ['open', 'renew', 'done']} as InboxItem;
    const {element} = await render([lock, ...items]);
    const lists = [...element.querySelectorAll('.card.list .row-list')];
    expect([...lists[0].querySelectorAll('a')].map((link) => visibleText(link))).toContain('Your lock on Fee elasticity notes ends at 18:00');
    expect([...lists[1].querySelectorAll('a')].map((link) => link.getAttribute('href'))).not.toContain('/inbox/inb_lock');
    expect(visibleText(element.querySelector('.page-head .context'))).toMatch(/^3 things wait for you/);
  });

  // AC-286 (R37.12): the request past its due time is marked overdue; the server's part is in
  // packages/server/tests/integration/test_step_approval_criteria.py.
  it('keeps a step approval past its due time open and says it is overdue, in warning ink (D123)', async () => {
    const late = {...item('inb_step8', 'approval', 'step:stp_01jfb0q4z6x8n2m4k6h8g0s008', 'Approve step 8 of EU fee benchmarks: Review and approve', '2026-12-19T09:31:00Z'), ends_at: '2026-12-20T16:00:00Z'};
    const {element} = await render([late]);
    const meta = element.querySelector('.card.list .row-list .cell.quiet')!;
    expect(visibleText(meta)).toBe('Ana Ruiz, Approval of a step · Payments · overdue since Dec 20, 17:00');
    expect(meta.querySelector('.deadline.warn-text')).not.toBeNull();
  });

  it('names a step approval by who asks, its run’s owner, and when it is due, without reading it as a result', async () => {
    const step = {...item('inb_step8', 'approval', 'step:stp_01jfb0q4z6x8n2m4k6h8g0s008', 'Approve step 8 of EU fee benchmarks: Review and approve', '2026-12-21T09:31:00Z'), ends_at: '2026-12-22T16:00:00Z'};
    const urls: string[] = [];
    const {element} = await render([step], urls);
    expect(visibleText(element.querySelector('.card.list .row-list .cell.quiet'))).toBe('Ana Ruiz, Approval of a step · Payments · due Dec 22, 17:00');
    expect(urls).toContain('/v1/runs?step=stp_01jfb0q4z6x8n2m4k6h8g0s008&limit=1');
    expect(urls.some((url) => url.startsWith('/v1/results/'))).toBe(false);
  });

  it('names a plan’s approval by who asks and when it is due, reading the request the item names, never a result', async () => {
    const plan = item('inb_plan', 'approval', 'req_plan_v5', 'Version 5 of Refunds redesign', '2026-12-21T08:10:00Z');
    const urls: string[] = [];
    const {element} = await render([plan], urls);
    expect(visibleText(element.querySelector('.card.list .row-list .cell.quiet'))).toBe('Ana Ruiz, Plan approval · Payments · due Dec 23, 17:00');
    expect(urls.some((url) => url.startsWith('/v1/results/'))).toBe(false);
  });

  it('shows when a decision is due once, in the row’s line, from the item’s end time', async () => {
    const asked = {...item('inb_decision', 'decision', 'dec_jpy', 'Ben Okafor asks you to decide: round JPY refunds up or down?', '2026-12-21T09:15:00Z'), ends_at: '2026-12-21T16:00:00Z'};
    const {element} = await render([asked]);
    const meta = element.querySelector('.card.list .row-list .cell.quiet')!;
    expect(visibleText(meta)).toBe('Ben Okafor, Decision · Payments · due 17:00');
    expect(meta.querySelector('.deadline')?.classList).toContain('warn-text');
  });

  it('asks those who may confirm to confirm the lessons that wait, saying who wrote them (D69)', async () => {
    const lessons = item('inb_lessons', 'notice', 'lessons:prj_payments', 'Confirm 2,403 agent lessons for Payments', '2026-12-21T08:00:00Z');
    const urls: string[] = [];
    const {element} = await render([lessons], urls);
    const waiting = element.querySelector('[aria-labelledby="wait-t"]')!;
    expect(visibleText(waiting.querySelector('a.row-link'))).toBe('Confirm 2,403 agent lessons for Payments');
    expect(visibleText(waiting.querySelector('.cell.quiet'))).toBe('From 2 agents and the import · Payments');
    expect(urls).toContain('/v1/lessons?project=prj_payments&shared=false&limit=50');
  });

  it('says what arrives here when nothing waits', async () => {
    const {element} = await render([]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Nothing waits for you');
    expect(visibleText(element.querySelector('.empty'))).toContain('Handoffs, requests to take work, decisions and approvals addressed to you appear here, from every project.');
  });

  it('says what still holds when the inbox cannot load', async () => {
    const {element} = await render('error');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Your inbox could not load');
    const alert = element.querySelector('bt-banner')!;
    expect(visibleText(alert)).toContain('baton could not load your inbox');
    expect(visibleText(alert)).toContain('Handoffs and requests still end on time.');
    expect([...alert.querySelectorAll('button')].map((button) => visibleText(button))).toEqual(['Try again']);
  });
});
