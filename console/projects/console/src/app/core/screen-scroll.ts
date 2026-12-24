import {ViewportScroller} from '@angular/common';
import {DestroyRef, type EnvironmentProviders, Injectable, inject, makeEnvironmentProviders, provideEnvironmentInitializer} from '@angular/core';
import {type ActivatedRouteSnapshot, NavigationEnd, NavigationStart, type Route, Router} from '@angular/router';

/**
 * Where the page scrolls after a navigation. Another screen starts at its top; Back and Forward come back to where
 * the reader was; a navigation that stays on the same screen (an item opened or closed in a sheet, a tab or filter in
 * the query) leaves the scroll alone, so the list the reader is working through stays where it was. A link to an
 * anchor (`#…`) scrolls to it, which the router's in-memory scrolling does.
 */
@Injectable({providedIn: 'root'})
export class ScreenScroll {
  private readonly router = inject(Router);
  private readonly scroller = inject(ViewportScroller);
  private readonly destroy = inject(DestroyRef);
  /** The scroll position each navigation left the page at, by its id, for Back and Forward. */
  private readonly positions = new Map<number, [number, number]>();
  private navigation = 0;
  private restoring: number | null = null;
  private screen: Route | null | undefined = undefined;

  start(): void {
    this.scroller.setHistoryScrollRestoration('manual');
    const events = this.router.events.subscribe((event) => {
      if (event instanceof NavigationStart) {
        this.positions.set(this.navigation, this.scroller.getScrollPosition());
        this.restoring = event.navigationTrigger === 'popstate' ? (event.restoredState?.navigationId ?? null) : null;
      } else if (event instanceof NavigationEnd) {
        this.navigation = event.id;
        const screen = screenOf(this.router.routerState.snapshot.root);
        const otherScreen = screen !== this.screen;
        this.screen = screen;
        const position = this.restoring === null ? undefined : this.positions.get(this.restoring);
        const anchor = !!this.router.parseUrl(event.urlAfterRedirects).fragment;
        // After the new screen has rendered, as the router's own scrolling waits.
        void rendered().then(() => {
          if (position) this.scroller.scrollToPosition(position, {behavior: 'instant'});
          else if (otherScreen && !anchor) this.scroller.scrollToPosition([0, 0], {behavior: 'instant'});
        });
      }
    });
    this.destroy.onDestroy(() => events.unsubscribe());
  }
}

/** The screen a navigation shows: the route of the deepest page in the primary outlet. */
function screenOf(root: ActivatedRouteSnapshot): Route | null {
  let route = root;
  while (route.firstChild) route = route.firstChild;
  return route.routeConfig;
}

function rendered(): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve);
    requestAnimationFrame(() => resolve());
  });
}

/** Starts the console's scrolling between screens; the router's in-memory scrolling keeps the anchors. */
export function provideScreenScroll(): EnvironmentProviders {
  return makeEnvironmentProviders([provideEnvironmentInitializer(() => inject(ScreenScroll).start())]);
}
