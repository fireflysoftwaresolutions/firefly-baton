import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {provideRouter} from '@angular/router';
import {beforeEach, describe, expect, it} from 'vitest';
import {ana, ben, expectNoAxeViolations, finding, lea, run, visibleText} from '../../../testing';
import type {Request, Result, ResultMark, Run} from '../api';
import {provideFixedClock} from '../time/clock';
import {StepApproval} from './step-approval';

const eight = 'stp_01jfb0q4z6x8n2m4k6h8g0s008';
const changedDe: ResultMark = {mark: 'source_changed', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2de', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', title: 'DE fees'}};
const missingFr: ResultMark = {mark: 'source_missing', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2fr', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2fr', kind: 'finding', title: 'FR fees'}};

/** The report under review, recorded under step 8, with Ben's passed peer review. */
const report = (): Result =>
  ({
    ...finding('res_01jfb0q4z6x8n2m4k6h8g0f2r6', 'x'),
    kind: 'report',
    details: {uri: 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx'},
    step: eight,
    checks: [
      {
        id: 'chk_01jfb0q4z6x8n2m4k6h8g0f2pr',
        result: 'res_01jfb0q4z6x8n2m4k6h8g0f2r6',
        kind: 'peer_review',
        outcome: 'passed',
        ran_by: {member: ben, agent: {id: 'agt_ben_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}, device: null, session: null, trust: 'mcp_connector', at: '2026-12-21T09:30:00Z'},
        ran_at: '2026-12-21T09:30:00Z',
      },
    ],
  }) as unknown as Result;

const request = (): Request =>
  ({
    id: 'req_01jfb0q4z6x8n2m4k6h8g0ap08',
    kind: 'approval',
    project: 'prj_eu_fee_launch',
    subject: `step:${eight}`,
    run: 'run_01jfb0q4z6x8n2m4k6h8g0f2b1',
    from: {member: ana, agent: null, device: null, session: null, trust: 'system', at: '2026-12-21T09:31:00Z'},
    to: {member: lea},
    text: {text: 'Step 8 waits for your approval.', author: null},
    due_at: '2026-12-22T16:00:00Z',
    state: 'open',
    created_at: '2026-12-21T09:31:00Z',
    version: 1,
  }) as unknown as Request;

@Component({
  imports: [StepApproval],
  template: `<bt-step-approval [run]="run" [step]="run.steps[7]" [request]="request()" [marks]="marks()" [results]="results()" playbook="Market and desk research, version 1" project="EU fee launch" [historyLink]="['/projects', 'acme', 'eu-fee-launch', 'history']" (approve)="approved.set($event)" (reject)="rejecting.set(true)" />`,
})
class Host {
  readonly run: Run = run();
  readonly request = signal<Request | null>(request());
  readonly marks = signal<readonly ResultMark[]>([changedDe]);
  readonly results = signal<readonly Result[]>([report()]);
  readonly approved = signal<readonly string[] | null>(null);
  readonly rejecting = signal(false);
}

async function render(setup?: (host: Host) => void) {
  const fixture = TestBed.createComponent(Host);
  setup?.(fixture.componentInstance);
  await fixture.whenStable();
  return {fixture, element: fixture.nativeElement as HTMLElement, host: fixture.componentInstance};
}

describe('StepApproval', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: [provideRouter([]), ...provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))]}));

  it('reads the marks first, then the evidence to approve against (AC-276)', async () => {
    const {element} = await render();
    const order = ['.marks-banner', 'fieldset.evidence'].map((selector) => element.querySelector(selector));
    expect(order.every(Boolean)).toBe(true);
    expect(order[0]!.compareDocumentPosition(order[1]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(visibleText(element.querySelector('.marks-banner'))).toBe('Uses 1 finding whose source changed: DE fees.');
    await expectNoAxeViolations(element);
  });

  describe('what the approver wrote (D78, D127)', () => {
    const nl = {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2n1', kind: 'finding' as const, title: 'NL fees'};
    const es = {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2e5', kind: 'finding' as const, title: 'ES fees'};
    const withInputs = (inputs: Partial<NonNullable<Request['approver_inputs']>>): Request => ({...request(), approver_inputs: {member: lea, inputs: 4, wrote_count: 0, wrote: [], produced: [], ...inputs}});
    const line = (element: HTMLElement) => visibleText(element.querySelector('.wrote'));

    it('says between the marks and the evidence which of the step’s inputs the approver wrote, or that they wrote none', async () => {
      const none = await render((host) => host.request.set(withInputs({})));
      expect(line(none.element)).toBe('You wrote none of its inputs.');
      const order = ['.marks-banner', '.wrote', 'fieldset.evidence'].map((selector) => none.element.querySelector(selector)!);
      expect(order[0].compareDocumentPosition(order[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(order[1].compareDocumentPosition(order[2]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      none.host.request.set(withInputs({wrote_count: 1, wrote: [nl]}));
      await none.fixture.whenStable();
      expect(line(none.element)).toBe('You wrote 1 of its 4 inputs: NL fees.');
      none.host.request.set(withInputs({wrote_count: 2, wrote: [nl, es]}));
      await none.fixture.whenStable();
      expect(line(none.element)).toBe('You wrote 2 of its 4 inputs: NL fees and ES fees.');
      // Each input it names links to it in History, as its Trace does (D873).
      expect([...none.element.querySelectorAll('.wrote a')].map((one) => one.getAttribute('href'))).toEqual([
        '/projects/acme/eu-fee-launch/history?from=result:res_01jfb0q4z6x8n2m4k6h8g0f2n1',
        '/projects/acme/eu-fee-launch/history?from=result:res_01jfb0q4z6x8n2m4k6h8g0f2e5',
      ]);
      none.host.request.set(withInputs({inputs: 30, wrote_count: 23, wrote: [nl, es]}));
      await none.fixture.whenStable();
      expect(line(none.element)).toBe('You wrote 23 of its 30 inputs: NL fees, ES fees and 21 more.');
    });

    it('keeps the inputs line with the marks, closer to them than to the evidence (DESIGN.md: inside is smaller)', async () => {
      const {element} = await render((host) => host.request.set(withInputs({})));
      const marks = element.querySelector('.marks-banner .banner')!.getBoundingClientRect();
      const wrote = element.querySelector('.wrote')!.getBoundingClientRect();
      const evidence = element.querySelector('form.decide')!.getBoundingClientRect();
      expect(wrote.top - marks.bottom).toBeLessThan(evidence.top - wrote.bottom);
    });

    it('tells an approver who produced what the step approves that they cannot approve it, keeping Reject… and no Approve', async () => {
      const {element} = await render((host) => host.request.set(withInputs({produced: [{id: 'res_01jfb0q4z6x8n2m4k6h8g0f2r6', kind: 'report', title: 'EU fee report'}]})));
      expect(line(element)).toBe('You wrote the report this step approves, so you cannot approve it. Ask another maintainer of EU fee launch.');
      const buttons = [...element.querySelectorAll('.actions .btn')].map((one) => visibleText(one));
      expect(buttons).toEqual(['Reject…']);
      // Nothing to approve against: no evidence to choose.
      expect(element.querySelector('fieldset.evidence')).toBeNull();
      await expectNoAxeViolations(element);
    });

    it('drops the hint to choose evidence once the approver cannot approve', async () => {
      const {fixture, element, host} = await render((one) => one.request.set(withInputs({})));
      // With nothing chosen the hint shows…
      (element.querySelector('fieldset.evidence input[type="checkbox"]') as HTMLInputElement).click();
      await fixture.whenStable();
      expect(element.querySelector('#evidence-hint')).not.toBeNull();
      // …and goes with the evidence when the request says the approver produced what the step approves.
      host.request.set(withInputs({produced: [{id: 'res_01jfb0q4z6x8n2m4k6h8g0f2r6', kind: 'report', title: 'EU fee report'}]}));
      await fixture.whenStable();
      expect(element.querySelector('#evidence-hint')).toBeNull();
    });

    it('says wrote when the approver both wrote the result and ran its check', async () => {
      const both = (): Result => {
        const one = report() as unknown as {attribution: {member: unknown}; checks: {ran_by: {member: unknown}}[]};
        return {...report(), attribution: {...one.attribution, member: lea}, checks: one.checks.map((check) => ({...check, ran_by: {...check.ran_by, member: lea}}))} as unknown as Result;
      };
      const {element} = await render((host) => {
        host.results.set([both()]);
        host.request.set(withInputs({produced: [{id: 'res_01jfb0q4z6x8n2m4k6h8g0f2r6', kind: 'report', title: 'EU fee report'}]}));
      });
      expect(line(element)).toBe('You wrote the report this step approves, so you cannot approve it. Ask another maintainer of EU fee launch.');
    });

    it('counts what the approver wrote or checked when the step approves more than one of their results', async () => {
      const {element} = await render((host) =>
        host.request.set(withInputs({produced: [{id: 'res_01jfb0q4z6x8n2m4k6h8g0f2r6', kind: 'report', title: 'EU fee report'}, {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2n1', kind: 'finding', title: 'NL fees'}]})),
      );
      expect(line(element)).toBe('You wrote or checked 2 of the results this step approves, so you cannot approve it. Ask another maintainer of EU fee launch.');
    });

    it('says the approver ran the check of what the step approves when that is why they cannot approve it', async () => {
      const ranByLea = (): Result => {
        const one = report() as unknown as {checks: {ran_by: {member: unknown}}[]};
        return {...report(), checks: one.checks.map((check) => ({...check, ran_by: {...check.ran_by, member: lea}}))} as unknown as Result;
      };
      const {element} = await render((host) => {
        host.results.set([ranByLea()]);
        host.request.set(withInputs({produced: [{id: 'res_01jfb0q4z6x8n2m4k6h8g0f2r6', kind: 'report', title: 'EU fee report'}]}));
      });
      expect(line(element)).toBe('You ran the peer review of the report this step approves, so you cannot approve it. Ask another maintainer of EU fee launch.');
    });

    it('says nothing of the approver’s inputs when the request does not carry them', async () => {
      const {element} = await render();
      expect(element.querySelector('.wrote')).toBeNull();
    });
  });

  it('names the step, its pinned playbook, the run at that step, who asks and when it is due', async () => {
    const {element} = await render();
    const lines = [...element.querySelectorAll('.sub')].map((one) => visibleText(one));
    expect(lines).toEqual(['Review and approve · Market and desk research, version 1 · Open the run at step 8', 'Asked by Ana Ruiz, the run’s owner, today at 10:31 · due Dec 22, 17:00']);
    expect(element.querySelector('.sub a')?.getAttribute('href')).toBe('/runs/run_01jfb0q4z6x8n2m4k6h8g0f2b1?step=8');
  });

  it('counts and names two marks of one kind, a missing source apart, and says when every record is unchanged', async () => {
    const two = await render((host) => host.marks.set([changedDe, {...changedDe, result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2es', kind: 'finding', title: 'ES fees'}}, missingFr]));
    expect([...two.element.querySelectorAll('.marks-banner li')].map((one) => visibleText(one))).toEqual(['Uses 2 findings whose source changed: DE fees and ES fees.', 'Uses 1 finding whose source is missing: FR fees.']);
    const unchanged = await render((host) => host.marks.set([]));
    expect(unchanged.element.querySelector('.marks-banner')).toBeNull();
    expect(visibleText(unchanged.element.querySelector('.unchanged'))).toBe('Every record it uses is unchanged since its check.');
  });

  it('approves against every check by default, and disables Approve with a hint when none is chosen', async () => {
    const {fixture, element, host} = await render();
    const box = element.querySelector<HTMLInputElement>('fieldset.evidence input[type="checkbox"]')!;
    expect(visibleText(box.closest('label'))).toBe('Peer review of EU fee report.docx · Ben Okafor · Claude Cowork · passed · 10:30');
    expect(box.checked).toBe(true);
    // Every check chosen: no hint to choose one.
    expect(element.querySelector('#evidence-hint')).toBeNull();
    const approve = [...element.querySelectorAll<HTMLButtonElement>('.actions button')].find((one) => visibleText(one) === 'Approve')!;
    expect(approve.classList.contains('primary')).toBe(true);
    approve.click();
    await fixture.whenStable();
    expect(host.approved()).toEqual(['chk_01jfb0q4z6x8n2m4k6h8g0f2pr']);
    box.click();
    await fixture.whenStable();
    expect(approve.disabled).toBe(true);
    expect(visibleText(element.querySelector('.hint'))).toBe('Choose at least one check to approve against.');
  });

  it('offers the step’s results as evidence when it requires no check', async () => {
    const {element} = await render((host) => host.results.set([{...report(), checks: []}]));
    expect(visibleText(element.querySelector('fieldset.evidence legend'))).toBe('Approve against this evidence');
    expect(visibleText(element.querySelector('fieldset.evidence label'))).toBe('Report EU fee report.docx · Ana Ruiz · Claude Code · recorded · 09:40');
  });
});
