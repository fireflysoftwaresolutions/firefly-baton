import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations} from '../../../testing';
import {AgentMark, Avatar, Marks, SessionMark, TeamMark, initials} from './identity';

@Component({
  imports: [Avatar, AgentMark, TeamMark, Marks, SessionMark],
  template: `
    <bt-avatar id="person" name="Ana Ruiz" [status]="status()" [decorative]="false" />
    <bt-avatar id="small" name="Lea Park" size="sm" />
    <bt-agent-mark id="agent" person="Ben Okafor" agent="Codex" [decorative]="false" />
    <bt-team-mark id="team" name="Payments" />
    <bt-marks id="stack" [names]="names()" />
    <bt-session-mark id="state" [state]="session()" />
  `,
})
class Host {
  readonly status = signal<'active' | 'idle' | 'stale' | null>('active');
  readonly session = signal<'active' | 'idle' | 'stale' | 'ended'>('stale');
  readonly names = signal(['Ana Ruiz', 'Ben Okafor', 'Lea Park']);
}

async function render() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const at = (id: string) => fixture.nativeElement.querySelector(`#${id}`) as HTMLElement;
  return {fixture, at};
}

describe('initials', () => {
  it('takes the first letters of the first and last names', () => {
    expect(initials('Ana Ruiz')).toBe('AR');
    expect(initials('Lea van der Park')).toBe('LP');
  });

  it('takes two letters of a single word and ignores punctuation', () => {
    expect(initials('ana@old-mac')).toBe('AN');
    expect(initials('  Payments ')).toBe('PA');
  });
});

describe('People, agents and teams', () => {
  it('names a person with their status for screen readers, and shows one status mark', async () => {
    const {fixture, at} = await render();
    const person = at('person');
    expect(person.textContent?.trim()).toBe('AR');
    expect(person.getAttribute('role')).toBe('img');
    expect(person.getAttribute('aria-label')).toBe('Ana Ruiz, active');
    expect(person.dataset['status']).toBe('active');
    fixture.componentInstance.status.set(null);
    await fixture.whenStable();
    expect(person.getAttribute('aria-label')).toBe('Ana Ruiz, no live session');
    expect(person.hasAttribute('data-status')).toBe(false);
  });

  it('hides a decorative avatar and draws the small size', async () => {
    const {at} = await render();
    const small = at('small');
    expect(small.getAttribute('aria-hidden')).toBe('true');
    expect(small.getBoundingClientRect().width).toBe(24);
  });

  it('always names the person an agent works for', async () => {
    const {at} = await render();
    const agent = at('agent');
    expect(agent.getAttribute('aria-label')).toBe('Codex, working for Ben Okafor');
    expect(agent.querySelector('.avatar')?.textContent?.trim()).toBe('BO');
    expect(agent.querySelector('.badge')).not.toBeNull();
  });

  it('draws a team as a square with its initials', async () => {
    const {at} = await render();
    const team = at('team');
    expect(team.textContent?.trim()).toBe('PA');
    expect(getComputedStyle(team).borderRadius).toBe('6px');
  });

  it('stacks at most four people, then counts the rest, and names them all', async () => {
    const {fixture, at} = await render();
    fixture.componentInstance.names.set(['Ana Ruiz', 'Ben Okafor', 'Lea Park', 'Cara Lind', 'Raj Mehta', 'Tom Nguyen']);
    await fixture.whenStable();
    const stack = at('stack');
    expect([...stack.querySelectorAll('.avatar')].map((one) => one.textContent?.trim())).toEqual(['AR', 'BO', 'LP', 'CL', '+2']);
    expect(stack.getAttribute('aria-label')).toBe('Ana Ruiz, Ben Okafor, Lea Park, Cara Lind, Raj Mehta and Tom Nguyen');
  });

  it('shows a session state by its shape and names it', async () => {
    const {at} = await render();
    const mark = at('state');
    expect(mark.classList).toContain('stale');
    expect(mark.getAttribute('aria-label')).toBe('Stale');
    expect(getComputedStyle(mark).borderTopStyle).toBe('dashed');
  });

  it('passes axe', async () => {
    const {fixture} = await render();
    await expectNoAxeViolations(fixture.nativeElement);
  });
});

@Component({
  imports: [AgentMark],
  template: `<span class="values" style="display:flex;align-items:center;gap:8px"><bt-agent-mark person="Lea Park" agent="Claude Cowork" /><span class="name">Lea Park · Claude Cowork</span></span>`,
})
class BesideName {}

describe('AgentMark beside a name', () => {
  it('keeps clear of the name it sits beside, its badge included, in any row that spaces them 8 px apart', async () => {
    const fixture = TestBed.createComponent(BesideName);
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    const badge = element.querySelector('.agent-mark .badge')!.getBoundingClientRect();
    const name = element.querySelector('.name')!.getBoundingClientRect();
    // The badge's own 2 px ring is the surface color; its edge keeps at least 4 px from the first letter.
    expect(name.left - badge.right).toBeGreaterThanOrEqual(4);
  });
});
