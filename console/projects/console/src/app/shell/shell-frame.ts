import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  Injectable,
  afterNextRender,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';
import {
  NavigationCancel,
  NavigationEnd,
  NavigationError,
  NavigationSkipped,
  Router,
  RoutesRecognized,
  type RouterStateSnapshot,
} from '@angular/router';
import {
  ICON_TABLE,
  Icon,
  LiveAnnouncer,
  Sidebar,
  type NavItem,
  type NavPlace,
} from 'baton-ui/core';
import { Projects, placeOf } from '../core/projects';
import { ConsoleSession } from '../core/session';
import { OWN_LINKS, placeLinks } from './nav';
import { Shell, railByDefault } from './shell';

/** Whether a navigation goes to a page inside the shell (every page but the gates: sign-in, a device's code, …). */
function intoShell(state: RouterStateSnapshot): boolean {
  return state.root.firstChild?.routeConfig?.component === Shell;
}

/**
 * The console's first navigation into the shell while it is pending, by its address: the sign-in check waits for
 * GET /v1/meta and GET /v1/me, then the page's code loads, and only then does the shell render. Null once the first
 * navigation has ended, and for a first page outside the shell (sign-in, a device's code), which paints no shell.
 */
@Injectable({ providedIn: 'root' })
export class FirstPaint {
  private readonly pending = signal<string | null>(null);
  readonly target = this.pending.asReadonly();

  constructor() {
    const subscription = inject(Router).events.subscribe((event) => {
      if (event instanceof RoutesRecognized)
        this.pending.set(intoShell(event.state) ? event.urlAfterRedirects : null);
      // A guard's redirect (to sign-in) cancels this navigation and starts the next, whose own address decides.
      else if (event instanceof NavigationCancel) this.pending.set(null);
      else if (
        event instanceof NavigationEnd ||
        event instanceof NavigationError ||
        event instanceof NavigationSkipped
      ) {
        this.pending.set(null);
        subscription.unsubscribe();
      }
    });
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }
}

/** Words that stand in for the reader's name over their own links, painted over in the skeleton tone. */
const STAND_IN_READER = 'Your name';
/** The frame's one status, spoken once while it shows and cleared when it leaves. */
const LOADING = 'Loading baton…';

/**
 * The shell before the reader is known (console.md, the shell; DESIGN.md, Skeleton loading): the header as it will be,
 * and the sidebar's three zones at their real size in the skeleton tone, with the place block drawn from the address
 * (a project's five modules, All projects' two, the organization's pages) or from the place this browser remembers.
 * It sits where the shell will, so nothing moves when the shell takes its place. It is busy, inert and hidden from
 * assistive technology; the page says "Loading baton…" once, politely.
 */
@Component({
  selector: 'bt-shell-frame',
  imports: [Icon, Sidebar],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- The icon table is a chunk main.ts starts at once, beside the sign-in check: the frame draws when it is there. -->
    @if (icons()) {
      <div class="app" inert aria-hidden="true">
        <header class="top">
          <span class="iconbtn menu-btn"><bt-icon name="menu" [size]="20" /></span>
          <span class="lockup">
            <img
              class="light"
              src="/brand/logos/firefly-baton-compact-color.svg"
              alt=""
              width="160"
              height="28"
            />
            <img
              class="dark"
              src="/brand/logos/firefly-baton-compact-reversed.svg"
              alt=""
              width="160"
              height="28"
            />
            <img
              class="sym light"
              src="/brand/logos/baton-symbol-color.svg"
              alt=""
              width="24"
              height="24"
            />
            <img
              class="sym dark"
              src="/brand/logos/baton-symbol-reversed.svg"
              alt=""
              width="24"
              height="24"
            />
          </span>
          <span class="find">
            <bt-icon name="search" />
            <span>Search or jump to</span>
            <kbd>{{ modifier }} K</kbd>
          </span>
          <span class="spacer"></span>
          <span class="iconbtn find-icon"><bt-icon name="search" [size]="20" /></span>
          <!-- The room of the shell's first connection status, Connecting…, kept empty so the icons beside it stay put;
               in a host as bt-live-status is, which keeps its place in the row (and its gap) where a phone hides it. -->
          <span class="live-host"><span class="live waiting"><span class="pulse"></span><span>Connecting…</span></span></span>
          <span class="iconbtn inbox-btn"><bt-icon name="inbox" [size]="20" /></span>
          <span class="iconbtn person"><span class="avatar reader"></span></span>
        </header>
        <nav
          bt-sidebar
          class="skeleton"
          aria-busy="true"
          [reader]="reader"
          [mine]="mine"
          [place]="place()"
          [foot]="foot()"
          [rail]="rail"
        >
          <span place-switch class="place-switch">
            <span class="place-tile" [class.org]="place().kind === 'org'"></span>
            <span class="t"><span class="name skel"></span></span>
            <bt-icon class="chev" name="chevron-down" />
          </span>
        </nav>
        <main></main>
      </div>
    }
  `,
  styles: `
    :host {
      position: fixed;
      inset: 0;
      z-index: 30;
      overflow: hidden;
      background: var(--canvas);
    }
    .waiting {
      visibility: hidden;
    }
    /* Nothing here is a control yet: no pointer over the search, the icons or the place switcher. */
    .find,
    .iconbtn,
    .place-switch {
      cursor: default;
    }
    /* The person menu's 32 px avatar, as person-menu.css draws it, in the skeleton tone. */
    .reader {
      display: block;
      width: 32px;
      height: 32px;
      border-radius: 50%;
      background: color-mix(in oklab, var(--surface), var(--text) 9%);
    }
  `,
})
export class ShellFrame {
  /** The address the console is going to. */
  readonly url = input.required<string>();
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  protected readonly icons = inject(ICON_TABLE);
  protected readonly modifier = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl';
  protected readonly rail = railByDefault();
  protected readonly reader = STAND_IN_READER;
  protected readonly mine: readonly NavItem[] = OWN_LINKS;
  /** The place the address names, else the one this browser remembers; unknown, three bars. */
  protected readonly place = computed<NavPlace>(() => {
    const place =
      placeOf(this.url()) ?? (this.projects.placeKnown() ? this.projects.place() : null);
    if (!place) return { kind: 'all', label: 'Where you work, loading', items: [], loading: true };
    return {
      kind: place.kind,
      label: 'Where you work, loading',
      items: placeLinks(place, { admin: false, asOf: null }),
    };
  });
  /** The foot leads to the other place: the organization, named once GET /v1/meta has answered, or back. */
  protected readonly foot = computed<NavItem>(() => {
    if (this.place().kind === 'org')
      return { label: 'Back to your last project', icon: 'arrow-left', link: '/inbox' };
    return {
      label: this.session.meta()?.organization?.name ?? 'Organization',
      sub: 'Organization',
      icon: 'building-2',
      link: '/org/people',
    };
  });

  constructor() {
    const announcer = inject(LiveAnnouncer);
    // After the first render, so the polite region is in the page before its words change.
    afterNextRender(() => announcer.announce(LOADING));
    // Once the shell has taken its place the status no longer holds; a newer message stays (WCAG 4.1.3).
    inject(DestroyRef).onDestroy(() => announcer.clear(LOADING));
  }
}
