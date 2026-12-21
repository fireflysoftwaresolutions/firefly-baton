import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations} from '../../../testing';
import {PageHeader} from './page-header';

@Component({
  imports: [PageHeader],
  template: `
    <div [style.width.px]="width()">
      <header bt-page-header heading="Board" [context]="context()" [busy]="busy()">
        <button class="btn" type="button">Filter</button>
      </header>
    </div>
  `,
})
class Host {
  readonly width = signal(1200);
  readonly context = signal<string | null>('4 people and 5 agent sessions in EU fee launch');
  readonly busy = signal(false);
}

async function render() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const header = fixture.nativeElement.querySelector('header') as HTMLElement;
  return {fixture, header};
}

describe('PageHeader', () => {
  it('shows the title in page type, one line of context and the controls on the right', async () => {
    const {fixture, header} = await render();
    const title = header.querySelector('h1')!;
    expect(title.textContent).toBe('Board');
    expect(getComputedStyle(title).fontSize).toBe('20px');
    expect(header.querySelector('.context')?.textContent).toBe('4 people and 5 agent sessions in EU fee launch');
    const button = header.querySelector('.page-actions button')!;
    expect(button.getBoundingClientRect().left).toBeGreaterThan(title.getBoundingClientRect().right);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('cuts a long context line instead of wrapping it', async () => {
    const {fixture, header} = await render();
    fixture.componentInstance.width.set(420);
    fixture.componentInstance.context.set('4 people and 5 agent sessions in EU fee launch, Fee pricing study and Payments, with 7 claims in 4 sources');
    await fixture.whenStable();
    const context = header.querySelector('.context') as HTMLElement;
    expect(context.getBoundingClientRect().height).toBe(20);
    expect(context.scrollWidth).toBeGreaterThan(context.clientWidth);
  });

  it('says it is loading as a polite status, and drops the line when there is none', async () => {
    const {fixture, header} = await render();
    fixture.componentInstance.busy.set(true);
    fixture.componentInstance.context.set('Loading the board…');
    await fixture.whenStable();
    expect(header.querySelector('.context')?.getAttribute('role')).toBe('status');
    fixture.componentInstance.context.set(null);
    await fixture.whenStable();
    expect(header.querySelector('.context')).toBeNull();
  });
});
