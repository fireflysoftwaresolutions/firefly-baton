import {Component, input} from '@angular/core';
import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {Router} from '@angular/router';
import {type TestRequest} from '@angular/common/http/testing';
import type {JournalEntry, Plan} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {consoleProviders, http, project} from '../../../testing/console-testing';
import {PlanText} from './plan-text';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const spec: Plan = {
  id: 'P-ii8hmdz02jjq',
  kind: 'spec',
  project: 'prj_payments',
  title: 'Refunds redesign',
  state: 'draft',
  version: 5,
  sha256: '9a7def9e1c2b3a4d',
  // As the server sends a draft whose approval version 5 reset: no approved version, and the reset in its revision.
  approved_version: null,
  approved_by: null,
  body: {text: '# Refunds redesign\n\n## Requirements\n\n- R4.3 Refunds keep the original currency.\n', author: lea},
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-21T08:00:00Z',
};
const revisions = [5, 4].map((version) => ({
  version,
  sha256: `${version}a7def9e1c2b`,
  body_changed: true,
  approval_reset_from: version === 5 ? 4 : null,
  reason: {text: version === 5 ? 'Add partial refunds' : 'Ready for approval', author: lea},
  attribution: {member: lea, agent: null, device: null, session: null, trust: 'device_hook' as const, at: '2026-12-21T08:00:00Z'},
  created_at: '2026-12-21T08:00:00Z',
}));

@Component({imports: [PlanText], template: `<bt-plan-text [current]="plan()" [version]="version()" />`})
class Host {
  readonly plan = input<Plan>(spec);
  readonly version = input<string | undefined>(undefined);
}

async function render(answers: Parameters<typeof open>[0] = {}) {
  return (await open(answers)).nativeElement as HTMLElement;
}

async function open(answers: {drift?: JournalEntry[]; plan?: Plan; version?: string; revisions?: typeof revisions; at?: string} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders([{path: '**', children: []}])});
  // The plan's project is one the reader can see, so its requirements trace in that project's History.
  const loading = TestBed.inject(Projects).load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [project('acme/payments', 'Payments', {id: 'prj_payments'})], next_cursor: null});
  await loading;
  // The address the reader came to, which the navigation has ended on before the text loads.
  if (answers.at) await TestBed.inject(Router).navigateByUrl(answers.at);
  const fixture = TestBed.createComponent(Host);
  if (answers.plan) fixture.componentRef.setInput('plan', answers.plan);
  if (answers.version) fixture.componentRef.setInput('version', answers.version);
  await serve(fixture, answers);
  return fixture;
}

/** Answers the text's reads as the server does, until none is left open. */
async function serve(fixture: ComponentFixture<Host>, answers: {drift?: JournalEntry[]; revisions?: typeof revisions}) {
  for (let round = 0; round < 6; round++) {
    const waiting: TestRequest[] = http().match(() => true);
    for (const request of waiting) {
      const url = request.request.url;
      if (url === `/v1/plans/${spec.id}` && request.request.params.get('version') === '4') request.flush({...spec, version: 4, body: {text: '# Refunds redesign\n\nVersion four.\n', author: lea}});
      else if (url === `/v1/plans/${spec.id}/revisions`) request.flush({items: answers.revisions ?? revisions, next_cursor: null});
      else if (url === `/v1/plans/${spec.id}/anchors`) request.flush([{anchor: 'R4.3', ref: 'plan:P-ii8hmdz02jjq#R4.3', first_version: 2}]);
      else if (url === '/v1/journal/entries') request.flush({items: answers.drift ?? [], next_cursor: null});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

describe('PlanText', () => {
  afterEach(() => window.scrollTo(0, 0));

  it('says in words where its approval stands, then the text with its outline and requirement links', async () => {
    const element = await render();
    expect(visibleText(element.querySelector('.approval'))).toBe('A draft again: version 5 changed the text approved at version 4, so it needs a new approval.');
    const outline = element.querySelector('.outline') as HTMLElement;
    expect([...outline.querySelectorAll('a')].map((link) => visibleText(link))).toEqual(['Refunds redesign', 'Requirements', 'R4.3']);
    const trace = element.querySelector('.plan-body a.trace') as HTMLAnchorElement;
    expect(trace.textContent).toBe('Trace R4.3');
    expect(trace.getAttribute('href')).toBe('/projects/acme/payments/history?from=plan%3AP-ii8hmdz02jjq%23R4.3');
    await expectNoAxeViolations(element);
  });

  // AC-101: the changelog line of the revision that reset an approval names the version that approval covered
  it('lists revisions newest first with a way to read an older version, read only', async () => {
    const element = await render();
    const rows = [...element.querySelectorAll('.revisions .row-item')] as HTMLElement[];
    expect(visibleText(rows[0].querySelector('.cell') as HTMLElement)).toBe('v5 · Lea Park: “Add partial refunds”');
    expect(visibleText(rows[0].querySelectorAll('.cell')[1] as HTMLElement)).toBe('sha 5a7def9e…, the approval of version 4 no longer holds');
    expect(visibleText(rows[1].querySelector('a') as HTMLElement)).toBe('Show version 4');
    TestBed.resetTestingModule();
    const past = await render({version: '4'});
    expect(visibleText(past.querySelector('bt-banner'))).toContain('You are reading version 4, read only. The current version is 5.');
    expect(visibleText(past.querySelector('.plan-body'))).toContain('Version four.');
  });

  it('ends the changelog line of version 4 with the approval of version 2 it reset, after version 3 kept the text (AC-101)', async () => {
    // Lea approved version 2, which the server wrote again as version 3; Ana's revision with a new body made version 4,
    // a draft, and the server answers it with no approved version and version 4 naming version 2 (approvePlan, revisePlan).
    const revision = (version: number, extra: Partial<(typeof revisions)[number]>) => ({...revisions[0], version, sha256: `${version}c4e1a9b0d7f2`, approval_reset_from: null, ...extra});
    const story = [
      revision(4, {approval_reset_from: 2, reason: {text: 'Add partial refunds', author: lea}}),
      revision(3, {sha256: '2c4e1a9b0d7f2', body_changed: false, reason: {text: 'Approved', author: lea}}),
      revision(2, {reason: {text: 'Ready for approval', author: lea}}),
    ];
    const element = await render({plan: {...spec, version: 4, state: 'draft', approved_version: null, approved_by: null}, revisions: story});
    const lines = [...element.querySelectorAll('.revisions .row-item')].map((row) => visibleText(row.querySelectorAll('.cell')[1] as HTMLElement));
    expect(lines).toEqual(['sha 4c4e1a9b…, the approval of version 2 no longer holds', 'sha 2c4e1a9b…, same text', 'sha 2c4e1a9b…']);
  });

  it('scrolls to the requirement a link names once the text has rendered, and only then: a reload of the same text leaves the reader where they are', async () => {
    // The link came from another screen or a fresh load: the navigation ended before the text loaded, so the router
    // found no R4.3 to scroll to. The requirement sits below a long summary, out of the first screen.
    const paragraphs = (words: string) => `${words}\n\n`.repeat(40);
    const long = {...spec, body: {text: `# Refunds redesign\n\n## Summary\n\n${paragraphs('Refunds run through one handler today.')}## Requirements\n\n- R4.3 Refunds keep the original currency.\n\n## Notes\n\n${paragraphs('A note.')}`, author: lea}};
    const fixture = await open({plan: long, at: `/plans/${spec.id}/text#R4.3`});
    const requirement = (fixture.nativeElement as HTMLElement).querySelector('li#R4\\.3') as HTMLElement;
    expect(Math.round(requirement.getBoundingClientRect().top)).toBe(0);
    // The reader reads on; the plan's settings change, and the same version of the text loads again.
    window.scrollTo(0, 0);
    fixture.componentRef.setInput('plan', {...long, updated_at: '2026-12-21T09:00:00Z'});
    await serve(fixture, {});
    await new Promise((resolve) => requestAnimationFrame(resolve));
    expect(window.scrollY).toBe(0);
  });

  it('warns when the body changed outside a revision, and says what a doc is', async () => {
    const drift = {id: 'jre_1', chain: 'c', seq: 1, type: 'plan.body_drift_detected', type_version: 1, recorded_at: '2026-12-21T09:00:00Z', subject: {type: 'plan', id: spec.id}, attribution: {member: lea, agent: null, device: null, session: null, trust: 'device_hook' as const, at: '2026-12-21T09:00:00Z'}, payload: {}, texts: [], client: {outage: false}, prev_hash: 'a', hash: 'b'} as JournalEntry;
    const element = await render({drift: [drift]});
    expect(visibleText(element.querySelector('bt-banner'))).toContain('The body devkit sent does not match version 5’s hash. It changed without a revision.');
    TestBed.resetTestingModule();
    const doc = await render({plan: {...spec, kind: 'doc', state: null, approved_version: null, approved_by: null}});
    expect(visibleText(doc.querySelector('.approval'))).toBe('A doc has versions and no approval.');
    expect(doc.querySelector('.plan-body a.trace')).toBeNull();
  });
});
