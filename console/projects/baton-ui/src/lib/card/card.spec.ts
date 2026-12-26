import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations} from '../../../testing';
import {Card} from './card';

@Component({
  imports: [Card],
  template: `
    <div class="grid queue" style="width: 1200px">
      <article bt-card class="span-4" heading="Ben waits for 3 Fees by country" meta="Ben Okafor, 1st in line since 10:31" kind="hourglass" tone="asks">
        <div class="chips"><span class="pill m-exclusive"><span class="lbl">3 Fees by country</span></span></div>
        <footer><button class="btn" type="button">Hand it over</button></footer>
      </article>
      <article bt-card class="span-4" [heading]="longTitle()" meta="Ana Ruiz, EU fee benchmarks, due 17:00" kind="badge-check" tone="asks">
        <p class="clamp-2">One line of body.</p>
        <footer><button class="btn" type="button">Review the step</button></footer>
      </article>
      <article bt-card class="span-4" heading="EU fee report" meta="Deliverable for Lea Park, due Jan 8" kind="package">
        <p>No actions here.</p>
      </article>
    </div>
  `,
})
class Host {
  readonly longTitle = signal('Approve step 5, desk research of the EU fee benchmarks for the pricing proposal');
}

async function render() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const cards = [...fixture.nativeElement.querySelectorAll('article')] as HTMLElement[];
  return {fixture, cards};
}

describe('Card', () => {
  it('is an article named by its title, with the title, one meta line and the kind tile', async () => {
    const {fixture, cards} = await render();
    const [first] = cards;
    const title = first.querySelector('h3')!;
    expect(first.getAttribute('aria-labelledby')).toBe(title.id);
    expect(title.textContent).toBe('Ben waits for 3 Fees by country');
    expect(getComputedStyle(title).fontSize).toBe('16px');
    expect(first.querySelector('.meta')?.textContent).toBe('Ben Okafor, 1st in line since 10:31');
    expect(first.querySelector('.kind.asks')?.getAttribute('aria-hidden')).toBe('true');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('lines up the actions of cards in a queue even when one title wraps', async () => {
    const {cards} = await render();
    const tops = cards.slice(0, 2).map((card) => card.querySelector('footer button')!.getBoundingClientRect().top);
    expect(cards[1].querySelector('h3')!.getBoundingClientRect().height).toBeGreaterThan(24);
    expect(tops[0]).toBe(tops[1]);
  });

  it('gives each card its own heading id', async () => {
    const {cards} = await render();
    const ids = cards.map((card) => card.getAttribute('aria-labelledby'));
    expect(new Set(ids).size).toBe(3);
  });

  it('draws a flat surface with a line edge and no shadow', async () => {
    const {cards} = await render();
    const style = getComputedStyle(cards[2]);
    expect(style.boxShadow).toBe('none');
    expect(style.borderTopWidth).toBe('1px');
    expect(style.borderRadius).toBe('8px');
  });
});
