import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Skeleton} from './skeleton';

@Component({
  imports: [Skeleton],
  template: `
    <section class="region" btSkeleton>
      <article class="card"><header><div class="t"><h3>A person’s name</h3><p class="meta">Team and work</p></div></header></article>
    </section>
  `,
})
class Host {}

describe('Skeleton', () => {
  it('marks the region busy, inert and hidden, and draws its text in the skeleton tone', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const region = fixture.nativeElement.querySelector('section') as HTMLElement;
    expect(region.getAttribute('aria-busy')).toBe('true');
    expect(region.hasAttribute('inert')).toBe(true);
    expect(region.getAttribute('aria-hidden')).toBe('true');
    const title = region.querySelector('h3') as HTMLElement;
    expect(getComputedStyle(title).color).toBe('rgba(0, 0, 0, 0)');
    expect(getComputedStyle(title).backgroundColor).not.toBe('rgba(0, 0, 0, 0)');
  });
});
