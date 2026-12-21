import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {userEvent} from 'vitest/browser';
import type {TraceEdge, TraceNode, TracePage} from 'baton-ui';
import {ana, expectNoAxeViolations, session, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {ConsoleSession} from '../../core/session';
import {TraceExplorerPage} from './trace';

const node = (ref: string, type: TraceNode['type'], label: string, extra: Partial<TraceNode> = {}): TraceNode => ({ref, type, label, state: null, attribution: null, unattributed: false, restricted: false, ...extra});
const edge = (from: string, relation: TraceEdge['relation'], to: string, depth: number): TraceEdge => ({id: `${from}>${to}`, from, relation, to, depth, created_at: `2026-12-21T08:0${depth}:00Z`});
const commit = node('commit:c3d4e5f', 'commit', 'c3d4e5f on feat/refunds', {
  state: 'approved',
  attribution: {member: ana, agent: {id: 'a', host_kind: 'claude_code'}, device: {name: 'ana-mbp', kind: 'local'}, session: null, trust: 'git_hook', at: '2026-12-21T08:31:00Z'},
});
const traced: TracePage = {
  start: commit,
  nodes: [
    node('activity:act', 'activity', 'Split the refund handler', {state: 'succeeded'}),
    node('item:T-ihu5cyodam75', 'item', 'Refunds API', {state: 'in_progress'}),
    node('plan:P-ii8hmdz02jjq#R4.3', 'requirement', 'Refunds keep the original currency'),
    node('plan:P-ii8hmdz02jjq', 'plan', 'Refunds redesign'),
    node('session:ses_old', 'session', 'An older session of Ana Ruiz', {restricted: true}),
    node('member:mbr_ana', 'member', 'Ana Ruiz'),
  ],
  edges: [
    edge('commit:c3d4e5f', 'wasGeneratedBy', 'activity:act', 1),
    edge('activity:act', 'baton:partOf', 'item:T-ihu5cyodam75', 2),
    edge('commit:c3d4e5f', 'wasAssociatedWith', 'session:ses_old', 1),
    edge('session:ses_old', 'actedOnBehalfOf', 'member:mbr_ana', 2),
    edge('item:T-ihu5cyodam75', 'baton:implements', 'plan:P-ii8hmdz02jjq#R4.3', 3),
    // One link beyond the three followed: the page asked for four to count it.
    edge('plan:P-ii8hmdz02jjq#R4.3', 'baton:partOf', 'plan:P-ii8hmdz02jjq', 4),
  ],
  next_cursor: null,
};

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  for (let round = 0; round < 4; round++) {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function open(from: string | undefined, reply: TracePage | 403 | 404 | 500 = traced, role: 'admin' | 'member' = 'admin') {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const signedIn = TestBed.inject(ConsoleSession).load();
  answer('/v1/me', me(role));
  await signedIn;
  const fixture = TestBed.createComponent(TraceExplorerPage);
  if (from) fixture.componentRef.setInput('from', from);
  await settle(fixture);
  if (from) {
    const request = http().expectOne((one) => one.url === '/v1/trace');
    if (typeof reply === 'number') request.flush({type: `https://baton.firefly.dev/problems/${reply === 404 ? 'not-found' : reply === 403 ? 'forbidden' : 'unavailable'}`, title: 'x', status: reply}, {status: reply, statusText: 'Error'});
    else {
      expect(request.request.params.get('node')).toBe(from);
      expect(request.request.params.get('hops')).toBe('4');
      request.flush(reply);
    }
    await settle(fixture);
  }
  return {fixture, element: fixture.nativeElement as HTMLElement};
}

describe('TraceExplorerPage', () => {
  afterEach(() => http().match(() => true));

  it('invites a start and turns what the reader types into a node reference', async () => {
    const {fixture, element} = await open(undefined);
    expect(visibleText(element.querySelector('.answer'))).toBe('Trace a change to the work and the people behind it.');
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    await userEvent.fill(element.querySelector('#trace-start') as HTMLInputElement, 'P-ii8hmdz02jjq#R4.3');
    await settle(fixture);
    (element.querySelector('button[type=submit]') as HTMLButtonElement).click();
    expect(navigate).toHaveBeenCalledWith(['/trace'], {queryParams: {from: 'plan:P-ii8hmdz02jjq#R4.3', direction: null, hops: null, as_of: null}});
    expect(element.querySelector('fieldset legend')?.textContent?.trim()).toBe('Direction');
    expect([...element.querySelectorAll('select option')].map((option) => option.textContent?.trim())).toEqual(['1', '2', '3', '4', '5']);
    await expectNoAxeViolations(element);
  });

  it('names the chain in one sentence and shows the outline to the links followed, counting those beyond', async () => {
    const {element} = await open('commit:c3d4e5f');
    expect(visibleText(element.querySelector('.answer'))).toBe(
      'Commit c3d4e5f on feat/refunds came from item T-ihu5cyodam75 “Refunds API”, made by Ana Ruiz with Claude Code on ana-mbp.',
    );
    const labels = [...element.querySelectorAll('.tnode .label')].map((label) => label.textContent);
    expect(labels).toContain('Refunds keep the original currency');
    expect(labels).not.toContain('Refunds redesign');
    expect(visibleText(element.querySelector('.beyond'))).toBe('1 more record lies more than 3 links away. Follow 5 links');
  });

  it('asks an admin why they open another member’s older session, sends the reason, and opens it', async () => {
    const {fixture, element} = await open('commit:c3d4e5f');
    const form = element.querySelector('.restricted-body form') as HTMLFormElement;
    expect(visibleText(form.querySelector('label'))).toBe('Why do you open Ana Ruiz’s older session?');
    expect(visibleText(form.querySelector('p.muted'))).toBe('baton records this read and your reason in Acme’s journal. Ana’s sessions from the last 24 hours open without a reason.');
    (form.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle(fixture);
    expect(visibleText(form.querySelector('[role=alert]'))).toBe('Write at least 10 characters, so the journal says why.');
    await userEvent.fill(form.querySelector('textarea')!, 'Audit of the refunds release');
    (form.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle(fixture);
    const request = http().expectOne('/v1/sessions/ses_old');
    expect(request.request.headers.get('X-Baton-Access-Reason')).toBe('Audit of the refunds release');
    request.flush(session({id: 'ses_old', state: 'ended', ended_at: '2026-12-18T17:31:00Z'}));
    await settle(fixture);
    expect(visibleText(element.querySelector('.opened'))).toContain('Opened: Claude Code on ana-mbp.');
  });

  it('tells anyone else that older sessions of others are for admins and auditors', async () => {
    const {element} = await open('commit:c3d4e5f', traced, 'member');
    expect(element.querySelector('.restricted-body form')).toBeNull();
    expect(visibleText(element.querySelector('.restricted-body'))).toBe('Ana Ruiz’s sessions older than 24 hours are visible to admins and auditors only.');
  });

  it('says what it knows when a start has no record, another project, or the walk failed', async () => {
    expect(visibleText((await open('commit:c3d4e5x', 404)).element.querySelector('.answer'))).toBe(
      'No record matches c3d4e5x. baton knows commits that its git hooks saw; check the SHA or start from the item.',
    );
    TestBed.resetTestingModule();
    expect(visibleText((await open('commit:0ff1ce5', 403)).element.querySelector('.answer'))).toBe(
      'You can trace only projects you can see. 0ff1ce5 belongs to a project you cannot see.',
    );
    TestBed.resetTestingModule();
    const failed = await open('commit:c3d4e5f', 500);
    expect(visibleText(failed.element.querySelector('[role=alert]'))).toBe('baton could not walk this trace. Try again');
  });
});
