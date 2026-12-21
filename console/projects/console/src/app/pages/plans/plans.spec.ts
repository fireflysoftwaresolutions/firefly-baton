import {Component, input} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import type {JournalEntry, Plan} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {consoleProviders, http, project} from '../../../testing/console-testing';
import {PlansPage} from './plans';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const plan = (id: string, title: string, extra: Partial<Plan> = {}): Plan => ({
  id,
  kind: 'spec',
  project: 'prj_payments',
  title,
  state: 'draft',
  version: 1,
  sha256: '9a7def9e1c2b3a4d',
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-21T08:00:00Z',
  ...extra,
});
const spec = plan('P-ii8hmdz02jjq', 'Refunds redesign', {
  version: 5,
  approved_version: 4,
  approved_by: lea,
  body: {text: '# Refunds redesign\n\n## Requirements\n\n- R4.3 Refunds keep the original currency.\n', author: lea},
});
const list = [spec, plan('P-fee', 'Fee rounding', {kind: 'bugfix', state: 'approved', version: 2, approved_version: 2, approved_by: lea, updated_at: '2026-12-19T08:00:00Z'}), plan('P-doc', 'Payments architecture', {kind: 'doc', state: null, updated_at: '2026-12-10T08:00:00Z'})];
const revisions = [5, 4].map((version) => ({
  version,
  sha256: `${version}a7def9e1c2b`,
  body_changed: true,
  approval_reset_from: version === 5 ? 4 : null,
  reason: {text: version === 5 ? 'Add partial refunds' : 'Ready for approval', author: lea},
  attribution: {member: lea, agent: null, device: null, session: null, trust: 'device_hook' as const, at: '2026-12-21T08:00:00Z'},
  created_at: '2026-12-21T08:00:00Z',
}));

async function serve(fixture: {whenStable(): Promise<unknown>}, answers: {plans?: Plan[]; drift?: JournalEntry[]; detail?: Plan} = {}) {
  for (let round = 0; round < 8; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const url = request.request.url;
      const version = request.request.params.get('version');
      if (url === '/v1/plans') request.flush({items: answers.plans ?? list, next_cursor: null});
      else if (url === `/v1/plans/${spec.id}` && version === '4') request.flush({...spec, version: 4, body: {text: '# Refunds redesign\n\nVersion four.\n', author: lea}});
      else if (url === `/v1/plans/${spec.id}`) request.flush(answers.detail ?? spec);
      else if (url === `/v1/plans/${spec.id}/revisions`) request.flush({items: revisions, next_cursor: null});
      else if (url === `/v1/plans/${spec.id}/anchors`) request.flush([{anchor: 'R4.3', ref: 'plan:P-ii8hmdz02jjq#R4.3', first_version: 2}]);
      else if (url === '/v1/journal/entries') request.flush({items: answers.drift ?? [], next_cursor: null});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

@Component({imports: [PlansPage], template: `<bt-plans-page owner="acme" repo="payments" [version]="version()" />`})
class Host {
  readonly version = input<string | undefined>(undefined);
}

async function render(answers: {plans?: Plan[]; drift?: JournalEntry[]; detail?: Plan} = {}, version?: string) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [project('acme/payments', 'Payments')], next_cursor: null});
  await loading;
  const fixture = TestBed.createComponent(Host);
  if (version) fixture.componentRef.setInput('version', version);
  await serve(fixture, answers);
  return fixture;
}

describe('PlansPage', () => {
  it('answers with the plans listed by state and reads the first one beside the list', async () => {
    const fixture = await render();
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('.answer'))).toBe('3 plans in Payments: 1 approved, 1 draft and 1 doc.');
    expect(element.querySelector('.plan-list a[aria-current=page]')?.textContent).toContain('Refunds redesign');
    expect(visibleText(element.querySelector('#plan-title'))).toBe('Refunds redesign');
    expect(visibleText(element.querySelector('.approval'))).toBe('Approved at version 4 by Lea Park. Version 5 changed the body, so it is a draft again.');
    expect(visibleText(element.querySelector('.meta'))).toBe('Spec Draft version 5 sha 9a7def9e…');
    await expectNoAxeViolations(element);
  });

  it('outlines the body, lists its requirements and links each one to the trace', async () => {
    const fixture = await render();
    const outline = fixture.nativeElement.querySelector('.outline') as HTMLElement;
    expect([...outline.querySelectorAll('a')].map((link) => visibleText(link))).toEqual(['Refunds redesign', 'Requirements', 'R4.3']);
    const trace = fixture.nativeElement.querySelector('.reader .body a.trace') as HTMLAnchorElement;
    expect(trace.textContent).toBe('Trace R4.3');
    expect(trace.getAttribute('href')).toBe('/trace?from=plan%3AP-ii8hmdz02jjq%23R4.3');
  });

  it('lists revisions newest first with a way to read an older version, read only', async () => {
    const fixture = await render();
    const revisions = [...fixture.nativeElement.querySelectorAll('.revisions li')] as HTMLElement[];
    expect(visibleText(revisions[0].querySelector('.line'))).toBe('v5 · Lea Park, 09:00: “Add partial refunds”');
    expect(visibleText(revisions[0].querySelector('.sub'))).toBe('sha 5a7def9e… · the approval of version 4 no longer holds');
    expect(visibleText(revisions[1].querySelector('a'))).toBe('Show version 4');
    TestBed.resetTestingModule();
    const past = await render({}, '4');
    expect(visibleText(past.nativeElement.querySelector('bt-banner'))).toContain('You are reading version 4, read only. The current version is 5.');
    expect(visibleText(past.nativeElement.querySelector('.reader .body'))).toContain('Version four.');
  });

  it('warns when the body changed outside a revision, and says what a doc is', async () => {
    const drift = {id: 'jre_1', chain: 'c', seq: 1, type: 'plan.body_drift_detected', type_version: 1, recorded_at: '2026-12-21T09:00:00Z', subject: {type: 'plan', id: spec.id}, attribution: {member: lea, agent: null, device: null, session: null, trust: 'device_hook' as const, at: '2026-12-21T09:00:00Z'}, payload: {}, texts: [], client: {outage: false}, prev_hash: 'a', hash: 'b'} as JournalEntry;
    const fixture = await render({drift: [drift]});
    expect(visibleText(fixture.nativeElement.querySelector('bt-banner'))).toContain('The body devkit sent does not match version 5’s hash. It changed without a revision.');
    TestBed.resetTestingModule();
    const doc = await render({plans: [plan('P-ii8hmdz02jjq', 'Payments architecture', {kind: 'doc', state: null})], detail: {...spec, kind: 'doc', state: null, approved_version: null, approved_by: null}});
    expect(visibleText(doc.nativeElement.querySelector('.approval'))).toBe('A doc has versions and no approval.');
    expect(doc.nativeElement.querySelector('.reader .body a.trace')).toBeNull();
  });

  it('says how plans get here when there are none', async () => {
    const fixture = await render({plans: []});
    expect(visibleText(fixture.nativeElement.querySelector('.answer'))).toBe('No plans in Payments yet.');
    expect([...fixture.nativeElement.querySelectorAll('bt-command code')].map((code) => visibleText(code as HTMLElement))).toEqual(['baton plan', 'dev plan new "…"']);
  });
});
