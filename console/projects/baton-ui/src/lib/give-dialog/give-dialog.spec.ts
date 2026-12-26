import {Component, signal, viewChild} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import {expectNoAxeViolations, openAfterEscapes} from '../../../testing';
import {GiveDialog, type GivePerson, type GiveTeam, type Given, type GiveSubject} from './give-dialog';

const person = (id: string, name: string, open: number, capacity: number, away: string | null = null): GivePerson => ({id, name, open, capacity, away});
const five = [person('raj', 'Raj Mehta', 1, 5, 'Jan 6'), person('cara', 'Cara Lind', 2, 4), person('ana', 'Ana Ruiz', 4, 5), person('ben', 'Ben Okafor', 3, 5), person('lea', 'Lea Park', 4, 5)];
const teams: GiveTeam[] = [
  {id: 'team_payments', name: 'Payments team', size: 3, laneOpen: 1},
  {id: 'team_ledger', name: 'Ledger team', size: 2, laneOpen: 0},
];
const nine = [...five, person('omar', 'Omar Haddad', 2, 5), person('ida', 'Ida Novak', 1, 4), person('tom', 'Tom Nguyen', 3, 4), person('mara', 'Mara Costa', 3, 5)];

@Component({
  imports: [GiveDialog],
  template: `<bt-give-dialog [subject]="subject()" [people]="people()" [teams]="teams" place="EU fee launch" [busy]="busy()" (given)="given.set($event)" />`,
})
class Host {
  readonly subject = signal<GiveSubject>({title: 'Fee cap tests for DE and NL', holder: {kind: 'person', id: 'raj', name: 'Raj Mehta', away: 'Jan 6'}});
  readonly people = signal<readonly GivePerson[]>(five);
  readonly teams = teams;
  readonly given = signal<Given | null>(null);
  readonly busy = signal(false);
  readonly dialog = viewChild.required(GiveDialog);
}

async function open(people: readonly GivePerson[] = five) {
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.people.set(people);
  await fixture.whenStable();
  fixture.componentInstance.dialog().open();
  await fixture.whenStable();
  const dialog = fixture.nativeElement.querySelector('dialog') as HTMLDialogElement;
  return {fixture, dialog};
}

const text = (element: Element | null) => (element?.textContent ?? '').replace(/\s+/g, ' ').trim();

describe('GiveDialog', () => {
  it('lists the people first, then the project’s teams under their own heading, as one radio group, the holder not selectable', async () => {
    const {fixture, dialog} = await open();
    expect(text(dialog.querySelector('h1'))).toBe('Give Fee cap tests for DE and NL to…');
    const groups = [...dialog.querySelectorAll('[role="group"]')];
    expect(groups.map((group) => document.getElementById(group.getAttribute('aria-labelledby')!)?.textContent)).toEqual(['People', 'Teams']);
    const people = [...groups[0].querySelectorAll('label')].map(text);
    // Each option's name says the person, then their load: "Ana Ruiz, 4 of 5 open".
    expect(people).toEqual(['Ana Ruiz, 4 of 5 open', 'Ben Okafor, 3 of 5 open', 'Cara Lind, 2 of 4 open', 'Lea Park, 4 of 5 open', 'Raj Mehta, Has it now']);
    expect([...groups[1].querySelectorAll('label')].map(text)).toEqual(['Payments team, 3 people, 1 open in its lane', 'Ledger team, 2 people, nothing in its lane']);
    const radios = [...dialog.querySelectorAll<HTMLInputElement>('input[type="radio"]')];
    expect(new Set(radios.map((radio) => radio.name)).size).toBe(1);
    expect(radios.find((radio) => radio.value === 'person:raj')?.disabled).toBe(true);
    expect(dialog.querySelector('input[type="search"]')).toBeNull();
    const go = dialog.querySelector<HTMLButtonElement>('button.primary')!;
    expect([text(go), go.disabled]).toEqual(['Give it', true]);
    expect(text(dialog.querySelector('textarea')!.labels![0])).toBe('Why, shown to Raj and the person you choose');
    expect(text(dialog.querySelector('.actions button:not(.primary)'))).toBe('Keep it with Raj');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('names a person with no open work as having nothing open, never as a fraction of their capacity', async () => {
    const {fixture, dialog} = await open([...five, person('tom', 'Tom Nguyen', 0, 0)]);
    const tom = [...dialog.querySelectorAll('[role="group"] label')].map(text).find((label) => label.startsWith('Tom'));
    expect(tom).toBe('Tom Nguyen, nothing open');
    dialog.querySelector<HTMLInputElement>('input[value="person:tom"]')!.click();
    await fixture.whenStable();
    expect(text(dialog.querySelectorAll('.consequences li')[1])).toBe('Tom Nguyen finds it in the inbox. Tom has nothing open, 1 after this.');
  });

  it('says what changes once someone is chosen, and gives it with the reason', async () => {
    const {fixture, dialog} = await open();
    dialog.querySelector<HTMLInputElement>('input[value="person:cara"]')!.click();
    await fixture.whenStable();
    expect([...dialog.querySelectorAll('.consequences li')].map(text)).toEqual([
      'Raj Mehta is away until Jan 6 and sees your reason when back.',
      'Cara Lind finds it in the inbox. Cara has 2 of 4 open, 3 after this.',
    ]);
    expect(text(dialog.querySelector('textarea')!.labels![0])).toBe('Why, shown to Raj and Cara');
    const reason = dialog.querySelector('textarea')!;
    reason.value = 'Raj is away until Jan 6 and the tests are due Jan 12.';
    reason.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    const go = dialog.querySelector<HTMLButtonElement>('button.primary')!;
    expect(text(go)).toBe('Give it to Cara');
    go.click();
    await fixture.whenStable();
    expect(fixture.componentInstance.given()).toEqual({
      to: {kind: 'person', id: 'cara', name: 'Cara Lind'},
      reason: 'Raj is away until Jan 6 and the tests are due Jan 12.',
      toast: 'Given to Cara Lind. Raj sees your reason when back.',
    });
  });

  it('names the give while baton works on it, and keeps it with the holder only once baton answers', async () => {
    const {fixture, dialog} = await open();
    dialog.querySelector<HTMLInputElement>('input[value="person:cara"]')!.click();
    fixture.componentInstance.busy.set(true);
    await fixture.whenStable();
    const [keep, go] = [...dialog.querySelectorAll<HTMLButtonElement>('.actions button')];
    expect([text(keep), keep.disabled, text(go), go.getAttribute('aria-busy')]).toEqual(['Keep it with Raj', true, 'Giving it to Cara…', 'true']);
    fixture.componentInstance.busy.set(false);
    await fixture.whenStable();
    expect([keep.disabled, text(go)]).toEqual([false, 'Give it to Cara']);
  });

  it('stays open through Escape after Escape while baton gives it, and Escape closes it once baton answers', async () => {
    const {fixture, dialog} = await open();
    await userEvent.click(dialog.querySelector<HTMLInputElement>('input[value="person:cara"]')!);
    await userEvent.type(dialog.querySelector('textarea')!, 'Raj is away until Jan 6.');
    // The person presses Give it to Cara, and the page sends it: focus stays on the button at work.
    await userEvent.click(dialog.querySelector<HTMLButtonElement>('button.primary')!);
    fixture.componentInstance.busy.set(true);
    await fixture.whenStable();
    expect(await openAfterEscapes(dialog)).toBe(true);
    fixture.componentInstance.busy.set(false);
    await fixture.whenStable();
    await userEvent.keyboard('{Escape}');
    expect(dialog.open).toBe(false);
  });

  it('says how many more characters the reason needs while the give waits for it, then how many are left (WCAG 3.3.2)', async () => {
    const {fixture, dialog} = await open();
    dialog.querySelector<HTMLInputElement>('input[value="person:cara"]')!.click();
    await fixture.whenStable();
    const reason = dialog.querySelector('textarea')!;
    const go = dialog.querySelector<HTMLButtonElement>('button.primary')!;
    const counter = () => text(document.getElementById(reason.getAttribute('aria-describedby') ?? '')!);
    expect([counter(), go.disabled]).toEqual(['10 more characters', true]);
    for (const [typed, said, waits] of [
      ['DE tests', '2 more characters', true],
      ['DE tests!', '1 more character', true],
      ['DE tests due', '488 left', false],
      // The field takes 500 characters, spaces included: what is left counts them too.
      ['  DE tests due  ', '484 left', false],
    ] as const) {
      reason.value = typed;
      reason.dispatchEvent(new Event('input'));
      await fixture.whenStable();
      expect([counter(), go.disabled]).toEqual([said, waits]);
    }
    expect(reason.maxLength).toBe(500);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('gives to a team’s lane, where the first of its people to take it holds it', async () => {
    const {fixture, dialog} = await open();
    dialog.querySelector<HTMLInputElement>('input[value="team:team_payments"]')!.click();
    await fixture.whenStable();
    expect(text(dialog.querySelectorAll('.consequences li')[1])).toBe('It goes to the Payments team’s lane: the first of its 3 people to take it holds it.');
    expect(text(dialog.querySelector('button.primary'))).toBe('Give it to the Payments team');
  });

  it('adds Find a person past 8 people: it takes the focus, filters people and teams, says the count, and names no match', async () => {
    const {fixture, dialog} = await open(nine);
    const find = dialog.querySelector<HTMLInputElement>('input[type="search"]')!;
    expect(find.getAttribute('placeholder')).toBe('Find a person');
    expect(document.activeElement).toBe(find);
    const type = async (words: string) => {
      find.value = words;
      find.dispatchEvent(new Event('input'));
      await fixture.whenStable();
    };
    const shown = () => [...dialog.querySelectorAll<HTMLElement>('[role="group"] label')].filter((one) => !one.closest('[hidden]')).map((one) => text(one.querySelector('b')));
    await type('Mara K');
    expect(text(dialog.querySelector('[role="status"]'))).toBe('Nobody in EU fee launch matches “Mara K”. Search by first or last name, or by team.');
    expect(shown()).toEqual([]);
    await type('');
    dialog.querySelector<HTMLInputElement>('input[value="person:cara"]')!.click();
    await type('pay');
    // The chosen one stays in view, and a heading with nothing under it hides.
    expect(shown()).toEqual(['Cara Lind', 'Payments team']);
    expect(text(dialog.querySelector('[role="status"]'))).toBe('1 person and 1 team match');
  });

  // AC-371: Give to… lists people first, then teams, finds a person among ten, and says what changes before it changes
  it('gives a step Ana has to Cara among ten people: the people with their load, then Research, Find a person, and what changes', async () => {
    const ten = [
      person('ana', 'Ana Ruiz', 3, 5),
      person('cara', 'Cara Lind', 2, 4),
      person('raj', 'Raj Mehta', 1, 5, 'Jan 6'),
      ...['Ben Okafor', 'Lea Park', 'Omar Haddad', 'Ida Novak', 'Tom Nguyen', 'Mara Costa', 'Sam Weber'].map((name) => person(name.split(' ')[0].toLowerCase(), name, 2, 5)),
    ];
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.subject.set({title: 'screen sources', holder: {kind: 'person', id: 'ana', name: 'Ana Ruiz', away: null}});
    fixture.componentInstance.people.set(ten);
    (fixture.componentInstance as {teams: GiveTeam[]}).teams = [{id: 'team_research', name: 'Research', size: 4, laneOpen: 2}];
    await fixture.whenStable();
    fixture.componentInstance.dialog().open();
    await fixture.whenStable();
    const dialog = fixture.nativeElement.querySelector('dialog') as HTMLDialogElement;
    const groups = [...dialog.querySelectorAll('[role="group"]')];
    expect(groups.map((group) => document.getElementById(group.getAttribute('aria-labelledby')!)?.textContent)).toEqual(['People', 'Teams']);
    const people = [...groups[0].querySelectorAll('label')].map(text);
    expect(people).toContain('Cara Lind, 2 of 4 open');
    expect(people).toContain('Raj Mehta, 1 of 5 open, away until Jan 6');
    expect(people).toContain('Ana Ruiz, Has it now');
    expect(dialog.querySelector<HTMLInputElement>('input[value="person:ana"]')!.disabled).toBe(true);
    expect([...groups[1].querySelectorAll('label b')].map(text)).toEqual(['Research']);
    const go = dialog.querySelector<HTMLButtonElement>('button.primary')!;
    expect(go.disabled).toBe(true);
    const find = dialog.querySelector<HTMLInputElement>('input[type="search"]')!;
    expect(find.getAttribute('placeholder')).toBe('Find a person');
    find.value = 'car';
    find.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    const shown = [...dialog.querySelectorAll<HTMLElement>('[role="group"] label')].filter((one) => !one.closest('[hidden]')).map((one) => text(one.querySelector('b')));
    expect(shown).toEqual(['Cara Lind']);
    dialog.querySelector<HTMLInputElement>('input[value="person:cara"]')!.click();
    await fixture.whenStable();
    expect([...dialog.querySelectorAll('.consequences li')].map(text)).toEqual(['Ana Ruiz is told, with your reason.', 'Cara Lind finds it in the inbox. Cara has 2 of 4 open, 3 after this.']);
    // Chosen, but with no reason yet: the give waits for the reason.
    expect(go.disabled).toBe(true);
    const reason = dialog.querySelector('textarea')!;
    reason.value = 'Cara screens the DE sources';
    reason.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect([text(go), go.disabled]).toEqual(['Give it to Cara', false]);
    go.click();
    await fixture.whenStable();
    expect(fixture.componentInstance.given()?.to).toEqual({kind: 'person', id: 'cara', name: 'Cara Lind'});
    // FN-2 in another project can be taken by 6 people: its dialog has no Find a person.
    fixture.componentInstance.people.set(ten.slice(0, 6));
    await fixture.whenStable();
    expect(dialog.querySelector('input[type="search"]')).toBeNull();
  });

  it('sets its legend on the options’ edge, with no padding of the browser’s', async () => {
    const {dialog} = await open();
    const legend = document.createRange();
    legend.selectNodeContents(dialog.querySelector('legend')!);
    const option = [...dialog.querySelectorAll<HTMLElement>('label.opt')].find((one) => !one.hidden)!;
    expect(legend.getBoundingClientRect().left).toBeCloseTo(option.getBoundingClientRect().left, 1);
  });
});
