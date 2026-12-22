import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {describe, expect, it} from 'vitest';
import {AssigneePicker, type PickOption} from './assignee-picker';

const OPTIONS: PickOption[] = [
  {key: 'person:mbr_ana', group: 'person', name: 'Ana Ruiz', sub: 'Research, writing; 4 of 5 open', write: {member: 'mbr_ana'}},
  {key: 'person:mbr_raj', group: 'person', name: 'Raj Mehta', sub: null, away: 'Away until Jan 6', write: {member: 'mbr_raj'}},
  {key: 'team:team_payments', group: 'team', name: 'Payments team', sub: '4 members; the first to take it holds it', write: {team: 'team_payments'}},
  {key: 'agent:agt_ana_claude', group: 'agent', name: 'Ana Ruiz · Claude', person: 'Ana Ruiz', agent: 'Claude', sub: '1 of 3 open', write: {agent: 'agt_ana_claude'}},
];

@Component({
  imports: [AssigneePicker],
  template: `<bt-assignee-picker [options]="options" [chosen]="chosen()" label="Assign…" (picked)="picked.set($event)" />`,
})
class Host {
  readonly options = OPTIONS;
  readonly chosen = signal<string | null>('person:mbr_ana');
  readonly picked = signal<PickOption | null>(null);
}

function render() {
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  const element = fixture.nativeElement as HTMLElement;
  return {fixture, element, open: () => (element.querySelector('button.pick-btn') as HTMLButtonElement).click()};
}

describe('AssigneePicker', () => {
  it('groups people, teams and agents, each agent named with its person', () => {
    const {element} = render();
    const groups = [...element.querySelectorAll('.pick-group')].map((group) => group.textContent?.trim());
    expect(groups).toEqual(['People', 'Teams', 'Agents']);
    const names = [...element.querySelectorAll('.opt-row .name')].map((name) => name.textContent?.trim());
    expect(names).toEqual(['Ana Ruiz', 'Raj Mehta', 'Payments team', 'Ana Ruiz · Claude']);
  });

  it('marks the chosen option pressed and says when someone is away', () => {
    const {element} = render();
    const rows = [...element.querySelectorAll<HTMLButtonElement>('.opt-row')];
    expect(rows.map((row) => row.getAttribute('aria-pressed'))).toEqual(['true', 'false', 'false', 'false']);
    expect(rows[1].querySelector('.away')?.textContent?.trim()).toBe('Away until Jan 6');
  });

  it('filters by name and by what they can do', async () => {
    const {fixture, element} = render();
    const field = element.querySelector('input[type="search"]') as HTMLInputElement;
    field.value = 'writing';
    field.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect([...element.querySelectorAll('.opt-row .name')].map((name) => name.textContent?.trim())).toEqual(['Ana Ruiz']);
    field.value = 'nobody here';
    field.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(element.querySelector('.pick-none')?.textContent?.trim()).toBe('Nobody matches “nobody here”.');
  });

  it('answers the option picked', () => {
    const {fixture, element} = render();
    (element.querySelectorAll<HTMLButtonElement>('.opt-row')[2]).click();
    fixture.detectChanges();
    expect(fixture.componentInstance.picked()?.key).toBe('team:team_payments');
  });
});
