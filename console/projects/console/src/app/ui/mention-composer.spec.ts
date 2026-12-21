import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {MentionComposer, type MentionCandidate} from './mention-composer';

@Component({
  imports: [MentionComposer],
  template: `<bt-mention-composer [candidates]="candidates" [error]="error()" (send)="sent.push($event)" />`,
})
class Host {
  readonly candidates: MentionCandidate[] = [
    {name: 'Ana Ruiz', kind: 'member', detail: 'Member'},
    {name: 'Ben Okafor', kind: 'member', detail: 'Member'},
    {name: 'Payments', kind: 'team', detail: 'Team'},
  ];
  readonly error = signal<string | null>(null);
  readonly sent: string[] = [];
}

async function render() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const field = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  return {fixture, field};
}

describe('MentionComposer', () => {
  it('suggests people and teams after @ and inserts the chosen handle with the keyboard', async () => {
    const {fixture, field} = await render();
    await userEvent.click(field);
    await userEvent.keyboard('Thanks @');
    await fixture.whenStable();
    const listbox = fixture.nativeElement.querySelector('[role=listbox]') as HTMLElement;
    expect([...listbox.querySelectorAll('[role=option]')].map((option) => visibleText(option.querySelector('.name')))).toEqual(['Ana Ruiz', 'Ben Okafor', 'Payments']);
    expect(field.getAttribute('aria-activedescendant')).toBe(listbox.querySelector('[role=option]')!.id);
    expect(fixture.nativeElement.querySelector('[role=status]').textContent).toBe('3 suggestions. Up and Down to choose, Enter to insert.');
    await userEvent.keyboard('ok');
    await fixture.whenStable();
    const options = () => [...fixture.nativeElement.querySelectorAll('[role=option]')].map((option) => visibleText((option as Element).querySelector('.name')));
    expect(options()).toEqual(['Ben Okafor']);
    await userEvent.keyboard('{Backspace}{Backspace}');
    await fixture.whenStable();
    await userEvent.keyboard('{ArrowDown}');
    await fixture.whenStable();
    expect(fixture.nativeElement.querySelector('[aria-selected=true]').textContent).toContain('Ben Okafor');
    await userEvent.keyboard('{ArrowUp}{Enter}');
    await fixture.whenStable();
    expect(field.value).toBe('Thanks @ana-ruiz ');
    expect(fixture.nativeElement.querySelector('[role=listbox]')).toBeNull();
    expect(document.activeElement).toBe(field);
  });

  it('closes the suggestions with Esc and keeps the text', async () => {
    const {fixture, field} = await render();
    await userEvent.click(field);
    await userEvent.keyboard('@be');
    await fixture.whenStable();
    expect(fixture.nativeElement.querySelector('[role=listbox]')).not.toBeNull();
    await userEvent.keyboard('{Escape}');
    await fixture.whenStable();
    expect(fixture.nativeElement.querySelector('[role=listbox]')).toBeNull();
    expect(field.value).toBe('@be');
  });

  it('sends the trimmed text, and shows a refusal in place', async () => {
    const {fixture, field} = await render();
    await userEvent.fill(field, '  Looks right  ');
    (fixture.nativeElement.querySelector('button[type=submit]') as HTMLButtonElement).click();
    expect(fixture.componentInstance.sent).toEqual(['Looks right']);
    fixture.componentInstance.error.set('Your comment was not posted: baton did not answer. Try again in a moment. Your text is kept below.');
    await fixture.whenStable();
    expect(visibleText(fixture.nativeElement.querySelector('[role=alert]'))).toContain('Your text is kept below.');
    expect(field.getAttribute('aria-invalid')).toBe('true');
    expect(field.value).toBe('  Looks right  ');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('passes the automated accessibility checks with the suggestions open', async () => {
    const {fixture, field} = await render();
    await userEvent.click(field);
    await userEvent.keyboard('@');
    await fixture.whenStable();
    await expectNoAxeViolations(fixture.nativeElement);
  });
});
