import {Component, signal, viewChild} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import {expectNoAxeViolations, openAfterEscapes, visibleText} from '../../../testing';
import {saidFor, type Said} from '../problem/said';
import {ReasonDialog, ReasonDialogResult} from './reason-dialog';

@Component({
  imports: [ReasonDialog],
  template: `
    <button type="button" id="opener" (click)="dialog().open()">Break claim…</button>
    <bt-reason-dialog
      heading="Break Ana Ruiz’s claim on src/api/**?"
      warning="Ana’s session is active now (last seen 20 s ago). She may be editing these files."
      reasonLabel="Reason (shown to Ana and kept in the journal)"
      [reasonHint]="reasonHint()"
      shortMessage="Write at least 10 characters, so Ana knows why."
      [confirmLabel]="confirmLabel()"
      safeLabel="Keep claim"
      actionLabel="Break claim"
      [busy]="busy()"
      [error]="error()"
      [needsStepUp]="needsStepUp()"
      lastSignIn="08:10"
      provider="Acme ID"
      [notice]="notice()"
      [stepUpWhy]="stepUpWhy()"
      [stepUpKept]="stepUpKept()"
      (stepUp)="stepUps = stepUps + 1"
      (confirmed)="results.push($event)"
      (closed)="closes = closes + 1"
    >
      <ul class="consequences"><li>Ben Okafor, 1st waiting, gets <code>src/api/users.py</code>.</li></ul>
    </bt-reason-dialog>
  `,
})
class Host {
  readonly dialog = viewChild.required(ReasonDialog);
  readonly confirmLabel = signal<string | undefined>('Break it even though Ana’s session is active');
  readonly busy = signal(false);
  readonly error = signal<string | Said | null>(null);
  readonly needsStepUp = signal(false);
  readonly notice = signal<string | null>(null);
  readonly reasonHint = signal<string | undefined>(undefined);
  readonly stepUpWhy = signal('actions that affect other people');
  readonly stepUpKept = signal('Your reason is kept');
  readonly results: ReasonDialogResult[] = [];
  closes = 0;
  stepUps = 0;
}

async function openDialog() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const opener: HTMLButtonElement = fixture.nativeElement.querySelector('#opener');
  opener.focus();
  opener.click();
  await fixture.whenStable();
  const dialog: HTMLDialogElement = fixture.nativeElement.querySelector('dialog');
  const action = () => [...dialog.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Break claim')!;
  return {fixture, dialog, action, opener};
}

describe('ReasonDialog', () => {
  it('opens as a modal titled by its question, focused on the reason field', async () => {
    const {dialog} = await openDialog();
    expect(dialog.open).toBe(true);
    expect(dialog.matches(':modal')).toBe(true);
    const title = dialog.querySelector('h1')!;
    expect(dialog.getAttribute('aria-labelledby')).toBe(title.id);
    expect(document.activeElement).toBe(dialog.querySelector('textarea'));
    expect(visibleText(dialog.querySelector('.consequences'))).toBe('Ben Okafor, 1st waiting, gets src/api/users.py.');
  });

  it('shows a hint in words under the label, never as a placeholder, and describes the field with it', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.reasonHint.set('For example: Sold it in December');
    await fixture.whenStable();
    fixture.componentInstance.dialog().open();
    await fixture.whenStable();
    const field: HTMLTextAreaElement = fixture.nativeElement.querySelector('textarea');
    const hint = fixture.nativeElement.querySelector('.field .hint') as HTMLElement;
    expect(visibleText(hint)).toBe('For example: Sold it in December');
    expect(field.getAttribute('placeholder')).toBeNull();
    expect(field.getAttribute('aria-describedby')!.split(' ')).toContain(hint.id);
  });

  it('keeps the focused field’s ring clear of its label, 8 px below it', async () => {
    const {dialog} = await openDialog();
    const field = dialog.querySelector('textarea')!;
    field.focus();
    const label = dialog.querySelector(`label[for="${field.id}"]`)!.getBoundingClientRect();
    const box = field.getBoundingClientRect();
    const style = getComputedStyle(field);
    const ring = parseFloat(style.outlineWidth) + Math.max(0, parseFloat(style.outlineOffset));
    expect(box.top - label.bottom).toBeGreaterThanOrEqual(8);
    expect(box.top - ring).toBeGreaterThanOrEqual(label.bottom);
  });

  it('enables the action only with a 10-character reason and the box checked, counting as you type', async () => {
    const {fixture, dialog, action} = await openDialog();
    const counter = dialog.querySelector('.counter')!;
    expect(counter.textContent).toBe('10 more characters');
    expect(action().disabled).toBe(true);
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out');
    await fixture.whenStable();
    expect(counter.textContent).toBe('490 left');
    expect(action().disabled).toBe(true);
    await userEvent.click(dialog.querySelector('input[type=checkbox]')!);
    await fixture.whenStable();
    expect(action().disabled).toBe(false);
  });

  it('counts what is left as the 500-character limit counts it, spaces included, and what is missing without them', async () => {
    const {fixture, dialog} = await openDialog();
    const counter = dialog.querySelector('.counter')!;
    const field = dialog.querySelector('textarea')!;
    await userEvent.type(field, '  Ana  ');
    await fixture.whenStable();
    expect(counter.textContent).toBe('7 more characters');
    await userEvent.clear(field);
    await userEvent.type(field, '  Ana is out  ');
    await fixture.whenStable();
    expect(counter.textContent).toBe('486 left');
  });

  it('says how to fix a short reason after the field is left', async () => {
    const {fixture, dialog} = await openDialog();
    const field = dialog.querySelector('textarea')!;
    await userEvent.type(field, 'short');
    field.blur();
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('.error'))).toBe('Write at least 10 characters, so Ana knows why.');
    expect(field.getAttribute('aria-invalid')).toBe('true');
    expect(field.getAttribute('aria-describedby')).toContain(dialog.querySelector('.error')!.id);
  });

  it('emits the trimmed reason and the confirmation', async () => {
    const {fixture, dialog, action} = await openDialog();
    await userEvent.type(dialog.querySelector('textarea')!, '  Ana is out today and Ben needs it.  ');
    await userEvent.click(dialog.querySelector('input[type=checkbox]')!);
    await fixture.whenStable();
    action().click();
    expect(fixture.componentInstance.results).toEqual([{reason: 'Ana is out today and Ben needs it.', confirmed: true}]);
  });

  it('keeps focus on the action while it works, so a keyboard user keeps their place, and sends nothing on a second press', async () => {
    const {fixture, dialog, action} = await openDialog();
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out today and Ben needs it.');
    await userEvent.click(dialog.querySelector('input[type=checkbox]')!);
    await fixture.whenStable();
    action().focus();
    fixture.componentInstance.busy.set(true);
    await fixture.whenStable();
    // The browser takes focus off a button that became disabled when it next renders, so a frame has to pass.
    await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    const busy =[...dialog.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Working…')!;
    expect(document.activeElement).toBe(busy);
    expect(busy.getAttribute('aria-disabled')).toBe('true');
    await userEvent.keyboard('{Enter}');
    expect(fixture.componentInstance.results).toEqual([]);
    fixture.componentInstance.busy.set(false);
    fixture.componentInstance.error.set('Only maintainers of Payments and organization admins can break claims.');
    await fixture.whenStable();
    expect(document.activeElement).toBe(action());
    expect(action().getAttribute('aria-disabled')).toBeNull();
  });

  it('holds the safe button while the action works, and the action says it is busy without moving', async () => {
    const {fixture, dialog, action} = await openDialog();
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out today and Ben needs it.');
    await userEvent.click(dialog.querySelector('input[type=checkbox]')!);
    await fixture.whenStable();
    const before = action().getBoundingClientRect().width;
    fixture.componentInstance.busy.set(true);
    await fixture.whenStable();
    const [safe, working] = [...dialog.querySelectorAll<HTMLButtonElement>('.actions button')];
    expect([visibleText(safe), safe.disabled, visibleText(working), working.getAttribute('aria-busy'), working.getAttribute('aria-disabled')]).toEqual(['Keep claim', true, 'Working…', 'true', 'true']);
    expect(Math.abs(working.getBoundingClientRect().width - before)).toBeLessThan(0.5);
    fixture.componentInstance.busy.set(false);
    await fixture.whenStable();
    expect([safe.disabled, working.getAttribute('aria-busy')]).toEqual([false, null]);
  });

  it('stays open through Escape after Escape while the action works, and Escape closes it once baton answers', async () => {
    const {fixture, dialog, action} = await openDialog();
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out today and Ben needs it.');
    await userEvent.click(dialog.querySelector('input[type=checkbox]')!);
    await fixture.whenStable();
    // The person presses Break claim, and the page sends it: focus stays on the button at work.
    await userEvent.click(action());
    fixture.componentInstance.busy.set(true);
    await fixture.whenStable();
    expect([await openAfterEscapes(dialog), fixture.componentInstance.closes]).toEqual([true, 0]);
    fixture.componentInstance.busy.set(false);
    await fixture.whenStable();
    await userEvent.keyboard('{Escape}');
    await fixture.whenStable();
    expect([dialog.open, fixture.componentInstance.closes]).toEqual([false, 1]);
  });

  it('shows a refusal in place, above the actions, as an alert', async () => {
    const {fixture, dialog} = await openDialog();
    fixture.componentInstance.error.set('Only maintainers of Payments and organization admins can break claims.');
    await fixture.whenStable();
    const alert = dialog.querySelector('[role=alert]')!;
    expect(visibleText(alert)).toBe('Only maintainers of Payments and organization admins can break claims.');
    expect(alert.closest('.error-line')?.nextElementSibling?.classList.contains('actions')).toBe(true);
  });

  it('offers Copy details beside a refusal the console has no sentence for, outside its alert, above the actions', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => void writes.push(text));
    const {fixture, dialog} = await openDialog();
    const at = new Date('2026-12-21T09:42:07Z');
    fixture.componentInstance.error.set(saidFor({problem: {type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500}, requestId: 'req-7c2e91d04a5b3f86', at}, 'fallback'));
    await fixture.whenStable();
    const alert = dialog.querySelector<HTMLElement>('[role=alert]')!;
    expect(visibleText(alert)).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    const copy = [...dialog.querySelectorAll('button')].find((button) => visibleText(button) === 'Copy details')!;
    expect(copy).toBeDefined();
    expect(copy.classList.contains('quiet')).toBe(false);
    expect(alert.contains(copy)).toBe(false);
    expect(alert.compareDocumentPosition(copy) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(copy.compareDocumentPosition(dialog.querySelector('.actions')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    copy.click();
    await fixture.whenStable();
    expect(writes).toEqual(['type: unavailable\nstatus: 500\ntime: 2026-12-21T09:42:07.000Z\nrequest: req-7c2e91d04a5b3f86']);
    await expectNoAxeViolations(dialog);
  });

  it('offers no Copy details beside a sentence of the console’s own or of the page’s', async () => {
    const {fixture, dialog} = await openDialog();
    const at = new Date('2026-12-21T09:42:07Z');
    fixture.componentInstance.error.set(saidFor({problem: {type: 'https://baton.firefly.dev/problems/forbidden', title: 'Forbidden', status: 403}, requestId: 'req-1', at}, 'fallback', {project: 'Payments'}));
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('[role=alert]'))).toBe('You cannot do this in Payments. Ask a maintainer of Payments.');
    expect([...dialog.querySelectorAll('button')].map((button) => visibleText(button))).not.toContain('Copy details');
    fixture.componentInstance.error.set('Write at least 10 characters, so Ana knows why.');
    await fixture.whenStable();
    expect([...dialog.querySelectorAll('button')].map((button) => visibleText(button))).not.toContain('Copy details');
  });

  it('closes with the safe button and gives focus back to the opener', async () => {
    const {fixture, dialog, opener} = await openDialog();
    [...dialog.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Keep claim')!.click();
    expect(dialog.open).toBe(false);
    await vi.waitFor(() => expect(fixture.componentInstance.closes).toBe(1));
    expect(document.activeElement).toBe(opener);
  });

  it('asks for a fresh sign-in when the action needs one, keeping what was typed', async () => {
    const {fixture, dialog, action} = await openDialog();
    fixture.componentInstance.needsStepUp.set(true);
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out today and Ben needs it.');
    await userEvent.click(dialog.querySelector('input[type=checkbox]')!);
    await fixture.whenStable();
    action().click();
    await fixture.whenStable();
    const panel = dialog.querySelector('.step-up')!;
    expect(visibleText(panel)).toBe(
      'Sign in again to confirm it is you baton asks for this before actions that affect other people. Your last sign-in was at 08:10; this needs one from the last 15 minutes. Your reason is kept, and you come back here. Back Sign in with Acme ID',
    );
    expect(document.activeElement).toBe(panel.querySelector('h2'));
    expect(fixture.componentInstance.results).toEqual([]);
    (panel.querySelectorAll('button')[1] as HTMLButtonElement).click();
    expect(fixture.componentInstance.stepUps).toBe(1);
    fixture.componentInstance.needsStepUp.set(false);
    fixture.componentInstance.notice.set('Signed in again at 10:44. Your reason is kept; check it and break when ready.');
    fixture.componentInstance.dialog().hideStepUp();
    await fixture.whenStable();
    expect(dialog.querySelector('textarea')!.value).toBe('Ana is out today and Ben needs it.');
    expect(visibleText(dialog.querySelector('.notice'))).toBe('Signed in again at 10:44. Your reason is kept; check it and break when ready.');
    action().click();
    expect(fixture.componentInstance.results).toEqual([{reason: 'Ana is out today and Ben needs it.', confirmed: true}]);
    await expectNoAxeViolations(dialog);
  });

  it('opens again with the reason of the last try when the page keeps it, and empty otherwise', async () => {
    const {fixture, dialog} = await openDialog();
    fixture.componentInstance.dialog().close();
    fixture.componentInstance.dialog().open({reason: 'Send surface requests to the desk'});
    await fixture.whenStable();
    expect(dialog.querySelector('textarea')!.value).toBe('Send surface requests to the desk');
    fixture.componentInstance.dialog().close();
    fixture.componentInstance.dialog().open();
    await fixture.whenStable();
    expect(dialog.querySelector('textarea')!.value).toBe('');
  });

  it('says in the fresh sign-in panel why this action needs it and what is kept, when the page words it', async () => {
    const {fixture, dialog, action} = await openDialog();
    fixture.componentInstance.needsStepUp.set(true);
    fixture.componentInstance.stepUpWhy.set('changes that reach every member’s agent');
    fixture.componentInstance.stepUpKept.set('Your choice and reason are kept');
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out today and Ben needs it.');
    await userEvent.click(dialog.querySelector('input[type=checkbox]')!);
    await fixture.whenStable();
    action().click();
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('.step-up p'))).toBe(
      'baton asks for this before changes that reach every member’s agent. Your last sign-in was at 08:10; this needs one from the last 15 minutes. Your choice and reason are kept, and you come back here.',
    );
  });

  it('passes the automated accessibility checks while open', async () => {
    const {dialog} = await openDialog();
    await expectNoAxeViolations(dialog);
  });
});
