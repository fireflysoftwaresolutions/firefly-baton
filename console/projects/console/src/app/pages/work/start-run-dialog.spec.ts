import {Component, viewChild} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {beforeEach, describe, expect, it, vi} from 'vitest';
import {userEvent} from 'vitest/browser';
import {Toasts} from 'baton-ui';
import {openAfterEscapes, run, session, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import type {Problem} from 'baton-ui';
import {ApiError} from '../../core/api';
import {StartRunDialog, startRunRefusal} from './start-run-dialog';

// Start a run… on Work's header (docs/design/run-view.md, Start a run…; D1122, D1123): a run with its goal and no
// steps yet, in the project Work shows, started with the person's console sign-in session (startRun), which works in
// no project, so it starts runs in any project she may see (D654, AC-453).

@Component({
  imports: [StartRunDialog],
  template: `<bt-start-run-dialog #dialog [project]="launch" />`,
})
class Host {
  readonly launch = project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu_fee_launch'});
  readonly dialog = viewChild.required<StartRunDialog>('dialog');
}

async function open() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  fixture.componentInstance.dialog().open();
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const dialog = element.querySelector<HTMLDialogElement>('dialog')!;
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  };
  const write = async (goal: string) => {
    const field = dialog.querySelector<HTMLTextAreaElement>('textarea, input')!;
    field.value = goal;
    field.dispatchEvent(new Event('input'));
    await settle();
  };
  const submit = async () => {
    dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
  };
  return {dialog, write, submit, settle};
}

describe('StartRunDialog', () => {
  beforeEach(async () => {
    TestBed.configureTestingModule({providers: consoleProviders([{path: 'runs/:run', children: []}])});
    const reader = me('member');
    const loaded = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', {...reader, principal: {...reader.principal, scopes: ['read', 'work'], session: {id: 'ses_lea_console'}}});
    await loaded;
  });

  it('asks what the run is for, and says what starting it does', async () => {
    const {dialog, submit} = await open();
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1')!)).toBe('Start a run in EU fee launch?');
    expect(visibleText(dialog.querySelector('label')!)).toBe('What is it for?');
    expect([...dialog.querySelectorAll('.consequences li')].map((li) => visibleText(li as HTMLElement))).toEqual([
      'You own it, and it starts in your console session, with no steps yet.',
      'Carry it into a session of EU fee launch for your agent to add its steps and run them.',
    ]);
    await submit();
    expect(visibleText(dialog)).toContain('Write what the run is for.');
    expect(http().match((request) => request.method === 'POST')).toHaveLength(0);
  });

  it('closes on Escape, except while it starts the run', async () => {
    const idle = await open();
    await userEvent.type(idle.dialog.querySelector('textarea, input')!, 'DE fee check');
    await userEvent.keyboard('{Escape}');
    expect(idle.dialog.open).toBe(false);
    const {dialog, settle} = await open();
    await userEvent.type(dialog.querySelector('textarea, input')!, 'DE fee check');
    await userEvent.click(dialog.querySelector('button[type="submit"]')!);
    await settle();
    // baton has not answered the start yet.
    http().expectOne((request) => request.method === 'POST' && request.url === '/v1/runs');
    expect(await openAfterEscapes(dialog)).toBe(true);
  });

  it('starts the run in the project with one call, then opens its page and says so (AC-453)', async () => {
    const {write, submit, settle, dialog} = await open();
    await write('  DE fee check ');
    await submit();
    const sent = http().expectOne((request) => request.method === 'POST' && request.url === '/v1/runs');
    expect(sent.request.body).toEqual({goal: 'DE fee check', project: 'prj_eu_fee_launch'});
    expect(sent.request.headers.get('Idempotency-Key')).toBeTruthy();
    expect(visibleText(dialog.querySelector('button[type="submit"]')!)).toBe('Starting the run…');
    sent.flush(run({id: 'run_01jfb0q4z6x8n2m4k6h8g0dfc1', goal: {text: 'DE fee check', author: null}, steps: []}), {status: 201, statusText: 'Created'});
    await settle();
    expect(TestBed.inject(Router).url).toBe('/runs/run_01jfb0q4z6x8n2m4k6h8g0dfc1');
    expect(TestBed.inject(Toasts).message()?.text).toBe('Started DE fee check in EU fee launch.');
    expect(dialog.open).toBe(false);
  });

  it('says which run her console session runs already, with a link to it, and keeps the goal', async () => {
    const {write, submit, settle, dialog} = await open();
    await write('DE fee check');
    await submit();
    http()
      .expectOne('/v1/runs')
      .flush({type: 'https://baton.firefly.dev/problems/transition-not-allowed', title: 'Transition not allowed', status: 409, detail: 'The session already has a live run.'}, {status: 409, statusText: 'Conflict'});
    await settle();
    answer('/v1/sessions/ses_lea_console', session({id: 'ses_lea_console', run: {id: 'run_01jfb0q4z6x8n2m4k6h8g0fc01', goal: 'Fee check', headline: 'no steps yet'}}));
    await settle();
    const alert = dialog.querySelector<HTMLElement>('[role="alert"]')!;
    expect(visibleText(alert)).toContain('Your console session already runs Fee check. Carry it into a session of EU fee launch first, then start this one.');
    expect(alert.querySelector('a')!.getAttribute('href')).toBe('/runs/run_01jfb0q4z6x8n2m4k6h8g0fc01');
    expect(visibleText(alert.querySelector('a')!)).toBe('Open Fee check');
    expect(dialog.querySelector<HTMLTextAreaElement>('textarea, input')!.value).toBe('DE fee check');
  });

  it('says a viewer cannot start runs in the project', async () => {
    const {write, submit, settle, dialog} = await open();
    await write('DE fee check');
    await submit();
    http().expectOne('/v1/runs').flush({type: 'https://baton.firefly.dev/problems/forbidden', title: 'Forbidden', status: 403}, {status: 403, statusText: 'Forbidden'});
    await settle();
    expect(visibleText(dialog.querySelector<HTMLElement>('[role="alert"]')!)).toBe('You view EU fee launch, so you cannot start runs in it.');
  });

  it('offers Copy details beside the sentence when baton fails to start the run with an error the console has no sentence for', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => void writes.push(text));
    const {write, submit, settle, dialog} = await open();
    await write('DE fee check');
    await submit();
    http().expectOne('/v1/runs').flush({type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500, instance: 'req-8d2c4e6a0b1f3957'}, {status: 500, statusText: 'Internal Server Error'});
    await settle();
    const alert = dialog.querySelector<HTMLElement>('[role="alert"]')!;
    expect(visibleText(alert)).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    const copy = [...dialog.querySelectorAll('button')].find((one) => visibleText(one) === 'Copy details')!;
    expect(copy).toBeDefined();
    expect(alert.contains(copy)).toBe(false);
    expect(copy.classList.contains('quiet')).toBe(false);
    copy.click();
    await settle();
    expect(writes[0]).toMatch(/^type: unavailable\nstatus: 500\ntime: \S+\nrequest: req-8d2c4e6a0b1f3957$/);
  });

  it('says each refusal of Start a run', () => {
    const refused = (status: number, slug: string) => new ApiError(status, {type: `https://baton.firefly.dev/problems/${slug}`, title: slug, status} as Problem, null);
    const say = (failure: ApiError) => startRunRefusal(failure, 'EU fee launch').text;
    expect(startRunRefusal(refused(409, 'transition-not-allowed'), 'EU fee launch', 'Fee check').text).toBe('Your console session already runs Fee check. Carry it into a session of EU fee launch first, then start this one.');
    expect(say(refused(403, 'forbidden'))).toBe('You view EU fee launch, so you cannot start runs in it.');
    expect(say(refused(409, 'archived-project'))).toBe('EU fee launch is archived: it takes no new runs.');
  });
});
