import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import type {Handoff, InboxItem, Request} from 'baton-ui';
import {ana, expectNoAxeViolations, visibleText} from 'baton-ui/testing';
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
const handoff = {id: 'hof_refunds', sender: {member: ana, agent: null, device: null, session: null, trust: 'device_hook', at: '2026-12-21T09:00:00Z'}, receiver: {kind: 'member', member: lea}, expires_at: {at: '2026-12-22T01:00:00Z', seconds_remaining: 1}} as unknown as Handoff;
const request = {id: 'req_export', kind: 'handoff', from: {member: cara}, to: {kind: 'member', member: lea}, due_at: '2026-12-21T11:00:00Z', subject: 'claim:clm_lea_export'} as unknown as Request;

async function serve(fixture: ComponentFixture<InboxPage>, inbox: InboxItem[] | 'error'): Promise<void> {
  for (let round = 0; round < 8; round++) {
    for (const open of http().match(() => true) as TestRequest[]) {
      const url = open.request.url;
      if (url === '/v1/inbox' && inbox === 'error') open.flush({type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 503}, {status: 503, statusText: 'Unavailable'});
      else if (url === '/v1/inbox') open.flush({items: inbox, next_cursor: null});
      else if (url === '/v1/handoffs/hof_refunds') open.flush(handoff);
      else if (url === '/v1/requests/req_export') open.flush(request);
      else open.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(inbox: InboxItem[] | 'error') {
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
  await serve(fixture, inbox);
  return {fixture, element: fixture.nativeElement as HTMLElement};
}

describe('InboxPage', () => {
  it('answers with what ends first and lists waiting items before those for information, each newest first', async () => {
    const {element} = await render(items);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 things wait for you; Cara Lind’s request ends first, at 12:00');
    expect([...element.querySelectorAll('.card.list h2')].map((heading) => visibleText(heading))).toEqual(['Waiting for you', 'For your information']);
    expect(visibleText(element.querySelector('.card.list .meta'))).toBe('From every project, the newest on top');
    const lists = [...element.querySelectorAll('.card.list .row-list')];
    expect([...lists[0].querySelectorAll('a')].map((link) => link.getAttribute('href'))).toEqual(['/inbox/inb_handoff', '/inbox/inb_request']);
    expect([...lists[0].querySelectorAll('.cell.quiet')].map((cell) => visibleText(cell))).toEqual(['Ana Ruiz, Handoff', 'Cara Lind, Handoff request']);
    expect([...lists[1].querySelectorAll('a')].map((link) => link.getAttribute('href'))).toEqual(['/inbox/inb_new', '/inbox/inb_old']);
    await expectNoAxeViolations(element);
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
    expect([...alert.querySelectorAll('button')].map((button) => visibleText(button))).toEqual(['Retry now']);
  });
});
