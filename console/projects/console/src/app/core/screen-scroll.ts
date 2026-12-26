import {ViewportScroller} from '@angular/common';
import {DOCUMENT, DestroyRef, type EnvironmentProviders, Injectable, inject, makeEnvironmentProviders, provideEnvironmentInitializer} from '@angular/core';
import {type ActivatedRouteSnapshot, NavigationEnd, NavigationStart, type Route, Router} from '@angular/router';
import {inboxMatcher} from './routes';

/**
 * Where the page scrolls after a navigation. Another screen starts at its top; Back and Forward come back to where
 * the reader was; a navigation that stays on the same screen (an item opened or closed in a sheet, a tab or filter in
 * the query) leaves the scroll alone, so the list the reader is working through stays where it was. A link to an
 * anchor (`#…`) scrolls to it, which the router's in-memory scrolling does, to just below the sticky top bar.
 */
@Injectable({providedIn: 'root'})
export class ScreenScroll {
  private readonly router = inject(Router);
  private readonly scroller = inject(ViewportScroller);
  private readonly destroy = inject(DestroyRef);
  private readonly document = inject(DOCUMENT);
  /** The scroll position each navigation left the page at, by its id, for Back and Forward. */
  private readonly positions = new Map<number, [number, number]>();
  private navigation = 0;
  private restoring: number | null = null;
  private screen: Screen | undefined = undefined;

  start(): void {
    this.scroller.setHistoryScrollRestoration('manual');
    // The viewport scroller scrolls an anchor to the window's top edge, under the sticky top bar (and the past moment's
    // bar when one shows): it lands below them, by the scroll padding the console's styles keep for them.
    this.scroller.setOffset(() => [0, parseFloat(getComputedStyle(this.document.documentElement).scrollPaddingTop) || 0]);
    const events = this.router.events.subscribe((event) => {
      if (event instanceof NavigationStart) {
        this.positions.set(this.navigation, this.scroller.getScrollPosition());
        this.restoring = event.navigationTrigger === 'popstate' ? (event.restoredState?.navigationId ?? null) : null;
      } else if (event instanceof NavigationEnd) {
        this.navigation = event.id;
        const screen = screenOf(this.router.routerState.snapshot.root);
        const otherScreen = !this.screen || screen.route !== this.screen.route || screen.params !== this.screen.params;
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

/** A screen: a route definition, and the path parameters that say which item, plan or project it shows. */
interface Screen {
  readonly route: Route | null;
  readonly params: string;
}

/**
 * The screen a navigation shows: the route of the deepest page in the primary outlet and the path parameters on the
 * way to it, so another item, plan or project on the same route is another screen. The inbox's item id is left out:
 * it opens the item in a sheet over the same list.
 */
function screenOf(root: ActivatedRouteSnapshot): Screen {
  const params: Record<string, string> = {};
  let route = root;
  for (;;) {
    Object.assign(params, route.params);
    if (!route.firstChild) break;
    route = route.firstChild;
  }
  if (route.routeConfig?.matcher === inboxMatcher) delete params['id'];
  return {route: route.routeConfig, params: JSON.stringify(Object.keys(params).sort().map((key) => [key, params[key]]))};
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
