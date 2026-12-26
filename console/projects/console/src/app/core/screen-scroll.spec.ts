import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Location, ViewportScroller} from '@angular/common';
import {provideLocationMocks} from '@angular/common/testing';
import {NavigationEnd, Router, provideRouter, withInMemoryScrolling} from '@angular/router';
import {RouterTestingHarness} from '@angular/router/testing';
import {filter, firstValueFrom} from 'rxjs';
import {inboxMatcher, projectMatcher} from './routes';
import {provideScreenScroll} from './screen-scroll';

/** A screen taller than the test window, so the window scrolls. */
@Component({selector: 'bt-tall-page', template: '', styles: ':host { display: block; height: 5000px; }'})
class Tall {}

/** A tall screen with a section far down, as a plan's requirement is. */
@Component({selector: 'bt-anchored-page', template: '<h2 id="fees" style="margin-top: 2000px">Fees</h2>', styles: ':host { display: block; height: 5000px; }'})
class Anchored {}

describe('the scroll position between screens', () => {
  let harness: RouterTestingHarness;
  let router: Router;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter(
          [
            // A list and its item open in a sheet: one screen, as the console's inbox is.
            {matcher: inboxMatcher, component: Tall},
            {path: 'history', component: Tall},
            {path: 'plans/:id/text', component: Anchored},
            // One route for every item, and one for every project's work: each item and each project is its own screen.
            {path: 'items/:id', component: Tall},
            {matcher: projectMatcher(['work']), component: Tall},
          ],
          withInMemoryScrolling({anchorScrolling: 'enabled'}),
        ),
        provideScreenScroll(),
        // Back as the browser's history does it, without leaving the test page.
        provideLocationMocks(),
      ],
    });
    harness = await RouterTestingHarness.create('/inbox');
    router = TestBed.inject(Router);
    // The router listens to Back from its first navigation, as at the console's start.
    router.initialNavigation();
    await rendered();
  });

  afterEach(() => {
    window.scrollTo(0, 0);
    document.documentElement.style.removeProperty('scroll-padding-top');
  });

  /** Navigates, then waits past the moment the page scrolls, a frame after the navigation ends. */
  async function go(navigate: () => Promise<unknown>): Promise<number> {
    const ended = firstValueFrom(router.events.pipe(filter((event) => event instanceof NavigationEnd)));
    await navigate();
    await ended;
    await rendered();
    return window.scrollY;
  }

  /** Past the frame after a navigation, when the page scrolls. */
  async function rendered(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await new Promise((resolve) => requestAnimationFrame(resolve));
  }

  it('stays where the reader was when only the open item or a query parameter changes', async () => {
    window.scrollTo(0, 600);
    expect(await go(() => harness.navigateByUrl('/inbox/inb_a'))).toBe(600);
    expect(await go(() => harness.navigateByUrl('/inbox/inb_b?tab=done'))).toBe(600);
    expect(await go(() => harness.navigateByUrl('/inbox'))).toBe(600);
  });

  it('starts another item at its top, though one route shows every item: its path parameter names another screen', async () => {
    expect(await go(() => harness.navigateByUrl('/items/T-parent'))).toBe(0);
    window.scrollTo(0, 600);
    expect(await go(() => harness.navigateByUrl('/items/T-child'))).toBe(0);
    // The same item with only a query parameter changed stays where the reader was.
    window.scrollTo(0, 600);
    expect(await go(() => harness.navigateByUrl('/items/T-child?tab=changes'))).toBe(600);
  });

  it('starts another project’s page at its top when the reader switches project', async () => {
    expect(await go(() => harness.navigateByUrl('/projects/acme/eu-fee-launch/work'))).toBe(0);
    window.scrollTo(0, 600);
    expect(await go(() => harness.navigateByUrl('/projects/acme/payments/work'))).toBe(0);
  });

  it('starts another screen at its top', async () => {
    window.scrollTo(0, 600);
    expect(await go(() => harness.navigateByUrl('/history'))).toBe(0);
  });

  it('leaves a link to an anchor on another screen to the router, which scrolls to the anchor', async () => {
    window.scrollTo(0, 600);
    expect(await go(() => harness.navigateByUrl('/history#fees'))).toBe(600);
  });

  it('scrolls an anchor to just below the top bar, by the scroll padding the console keeps for it, not under the bar', async () => {
    // The console's sticky top bar, and the past moment's bar under it when one shows, keep this much of the page.
    document.documentElement.style.setProperty('scroll-padding-top', '72px');
    await go(() => harness.navigateByUrl('/plans/P-1/text#fees'));
    // The router, and a page whose text loads after the navigation, scroll to an anchor through the viewport scroller.
    TestBed.inject(ViewportScroller).scrollToAnchor('fees');
    expect(Math.round(document.getElementById('fees')!.getBoundingClientRect().top)).toBe(72);
  });

  it('comes back to where the reader was on Back', async () => {
    window.scrollTo(0, 600);
    expect(await go(() => harness.navigateByUrl('/history'))).toBe(0);
    expect(await go(async () => TestBed.inject(Location).back())).toBe(600);
  });
});
