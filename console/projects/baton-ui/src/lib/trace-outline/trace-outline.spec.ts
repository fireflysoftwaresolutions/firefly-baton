import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {ana, expectNoAxeViolations, spokenText, visibleText} from '../../../testing';
import type {TraceEdge, TraceNode, TracePage} from '../api';
import {TraceOutline} from './trace-outline';

const node = (ref: string, type: TraceNode['type'], label: string, state: string | null = null, extra: Partial<TraceNode> = {}): TraceNode => ({ref, type, label, state, unattributed: false, restricted: false, ...extra});
const edge = (id: string, from: string, relation: TraceEdge['relation'], to: string, depth = 1): TraceEdge => ({id, from, relation, to, depth, created_at: `2026-12-21T09:0${depth}:00Z`});

const commit = node('commit:c3d4e5f', 'commit', 'c3d4e5f on feat/refunds', 'passed', {attribution: {member: ana, agent: null, device: null, session: null, trust: 'git_hook', at: '2026-12-21T09:31:00Z'}});
const activity = node('activity:act_1', 'activity', 'Split the refund handler', 'succeeded');
const session = node('session:ses_1', 'session', 'Claude Code on ana-mbp, Dec 21, 09:58', 'ended');
const item = node('item:T-ihu5cyodam75', 'item', 'Refunds API', 'in_review');
const page: TracePage = {
  start: commit,
  nodes: [activity, session, item],
  edges: [
    edge('tre_1', 'commit:c3d4e5f', 'wasGeneratedBy', 'activity:act_1'),
    edge('tre_2', 'activity:act_1', 'baton:partOf', 'item:T-ihu5cyodam75', 2),
    edge('tre_3', 'commit:c3d4e5f', 'wasAssociatedWith', 'session:ses_1'),
    edge('tre_4', 'activity:act_1', 'wasAssociatedWith', 'session:ses_1', 2),
    edge('tre_5', 'item:T-ihu5cyodam75', 'baton:implements', 'requirement:P-hidden#R1', 3),
  ],
  next_cursor: null,
};

@Component({
  imports: [TraceOutline],
  template: `<bt-trace-outline [page]="page()" direction="up" [traceHref]="href" (follow)="followed.push($event)" (details)="opened.push($event.ref)" />`,
})
class Host {
  readonly page = signal(page);
  readonly href = (ref: string) => `/trace?from=${encodeURIComponent(ref)}`;
  readonly followed: string[] = [];
  readonly opened: string[] = [];
}

@Component({
  imports: [TraceOutline],
  template: `
    <bt-trace-outline [page]="page()" direction="up" [traceHref]="href">
      <ng-template #restricted let-node><p class="reason-slot">Reason form for {{ node.ref }}</p></ng-template>
    </bt-trace-outline>
  `,
})
class RestrictedHost {
  readonly page = signal<TracePage>({
    ...page,
    nodes: page.nodes.map((one) => (one.type === 'session' ? {...one, label: 'An older session of another member', state: null, restricted: true} : one)),
  });
  readonly href = (ref: string) => `/trace?from=${encodeURIComponent(ref)}`;
}

describe('TraceOutline', () => {
  it('shows a restricted session with its generic label and the page’s content, without details', async () => {
    const fixture = TestBed.createComponent(RestrictedHost);
    await fixture.whenStable();
    const row = fixture.nativeElement.querySelector('.tnode.restricted') as HTMLElement;
    expect(visibleText(row.querySelector('.label'))).toBe('An older session of another member');
    expect(row.querySelector('bt-state-chip')).toBeNull();
    expect([...row.querySelectorAll('button')].map((button) => button.textContent)).toEqual([]);
    expect(visibleText(fixture.nativeElement.querySelector('.reason-slot'))).toBe('Reason form for session:ses_1');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('nests each cause under its result with the link in plain words, read before the node', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const rows = [...fixture.nativeElement.querySelectorAll('.tnode')] as HTMLElement[];
    expect(rows.map((row) => visibleText(row.querySelector('.rel') ?? row.querySelector('.type')))).toEqual([
      'Commit', 'produced by', 'part of', 'implements', 'made in', 'made in',
    ]);
    const activityRow = rows[1];
    expect(spokenText(activityRow)).toMatch(/^produced by, Activity, Split the refund handler, Succeeded/);
    expect(visibleText(rows[0].querySelector('.chips'))).toBe('Passed Verified hook');
  });

  it('shows a node reached twice once, then “shown above” pointing back to it', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const repeats = fixture.nativeElement.querySelectorAll('.repeat');
    expect(repeats.length).toBe(1);
    expect(visibleText(repeats[0])).toBe('made in Session Claude Code on ana-mbp, Dec 21, 09:58 shown above');
    const sessionRows = [...fixture.nativeElement.querySelectorAll('.tnode:not(.repeat) .label')].filter((el) => (el as HTMLElement).textContent?.startsWith('Claude Code'));
    expect(sessionRows.length).toBe(1);
    const above = repeats[0].querySelector('a') as HTMLAnchorElement;
    expect(above.getAttribute('href')).toBe('#node-session-ses_1');
    above.click();
    expect((document.activeElement as HTMLElement).id).toBe('node-session-ses_1');
    expect(visibleText(document.activeElement as HTMLElement)).toContain('Claude Code on ana-mbp');
  });

  it('counts links to records the reader cannot see, without naming them', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    expect(visibleText(fixture.nativeElement.querySelector('.hidden-node'))).toBe('implements 1 linked record in a project you cannot see');
  });

  it('follows a node in place and opens its details', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const link = fixture.nativeElement.querySelector('a.btn') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/trace?from=activity%3Aact_1');
    link.click();
    (fixture.nativeElement.querySelector('button') as HTMLButtonElement).click();
    expect(fixture.componentInstance.followed).toEqual(['activity:act_1']);
    expect(fixture.componentInstance.opened).toEqual(['commit:c3d4e5f']);
    await expectNoAxeViolations(fixture.nativeElement);
  });
});
