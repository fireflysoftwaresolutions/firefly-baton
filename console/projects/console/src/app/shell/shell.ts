import {Component, DestroyRef, ElementRef, afterRenderEffect, computed, effect, inject, signal, viewChild} from '@angular/core';
import {NavigationEnd, Router, RouterLink, RouterOutlet} from '@angular/router';
import {filter} from 'rxjs';
import {Banner, Clock, Icon, SheetHost, Sidebar, Tips, absoluteTime, clockWithSeconds, READER_TIME_ZONE} from 'baton-ui/core';

import {InboxCount} from '../core/inbox-count';
import {LiveStream} from '../core/live-stream';
import {ConsoleSession} from '../core/session';
import {Projects} from '../core/projects';
import {ReadOnlyState} from '../core/read-only';
import {TimeControl} from '../core/time-control';
import {LiveStatus} from './live-status';
import {ConsoleNav} from './nav';
import {CommandPalette} from '../ui/command-palette';
import {PALETTE_REQUESTS} from './palette-requests';
import {TimeControlPanel} from '../ui/time-control';
import {PersonMenu} from './person-menu';
import {PlaceSwitcher} from './place-switcher';
import {SessionExpiry} from './session-expiry';
import {ShortcutList, Shortcuts} from './shortcuts';

/**
 * The console shell (console.md, the shell): the header with the lockup (to the Inbox, the console's home), search,
 * the connection status, the inbox and the person menu; the sidebar in three zones, whose place block is the only
 * scope control; the content; and on phones the same sidebar as a menu sheet from the left.
 */
@Component({
  selector: 'bt-shell',
  imports: [Banner, CommandPalette, Icon, LiveStatus, PersonMenu, PlaceSwitcher, RouterLink, RouterOutlet, SessionExpiry, ShortcutList, Sidebar, TimeControlPanel],
  templateUrl: './shell.html',
  styleUrl: './shell.css',
})
export class Shell {
  protected readonly inbox = inject(InboxCount);
  protected readonly live = inject(LiveStream);
  protected readonly readOnly = inject(ReadOnlyState);
  private readonly shellClock = inject(Clock);
  /** A break-glass sign-in (R61.8): 1 hour, reaching only sign-in, people and reads; every admin was told. */
  protected readonly breakGlass = computed(() => {
    const me = this.session.me();
    if (!me?.principal.break_glass) return null;
    const ends = me.principal.session_expires_at;
    return {ends: ends ? absoluteTime(new Date(ends), this.shellClock.now(), this.zone) : 'the end of the hour', organization: me.organization.name};
  });
  protected readonly sheets = inject(SheetHost);
  protected readonly time = inject(TimeControl);
  protected readonly nav = inject(ConsoleNav);
  private readonly paletteRequests = inject(PALETTE_REQUESTS);
  private readonly asOfRow = viewChild<ElementRef<HTMLElement>>('asOfRow');
  private readonly projects = inject(Projects);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly session = inject(ConsoleSession);
  private readonly drawer = viewChild.required<ElementRef<HTMLDialogElement>>('drawer');
  private readonly shortcutList = viewChild.required(ShortcutList);
  protected readonly drawerOpen = signal(false);
  /** Icons only: by default from 760 to 1099 px, and wherever the reader collapsed the sidebar. */
  protected readonly rail = signal(railByDefault());
  protected readonly modifier = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl';
  protected readonly lastHeard = computed(() => {
    const heard = this.live.lastHeard();
    return heard ? clockWithSeconds(heard, this.zone) : null;
  });
  /** What the past moment shows: "Payments", or the organization on screens across projects. */
  protected readonly pastNoun = computed(() => this.projects.current()?.name ?? this.session.me()?.organization.name ?? 'the organization');
  protected readonly inboxLabel = computed(() =>
    this.inbox.known() && this.inbox.waiting() > 0 ? `Inbox, ${this.inbox.label()} waiting` : 'Inbox',
  );

  constructor() {
    inject(Tips).watch();
    const shortcuts = inject(Shortcuts);
    shortcuts.attach({
      focusSearch: () => this.openPalette(),
      showList: () => this.shortcutList().open(),
      openMenu: async () => {
        this.openDrawer();
        await new Promise((resolve) => requestAnimationFrame(resolve));
      },
    });
    this.live.connect();
    // Service information: the server clock for relative times and lease ends, and the organization's name.
    void this.session.ensureMeta();
    void this.projects.load();
    void this.inbox.refresh();
    effect(() => storeRail(this.rail()));
    const router = inject(Router);
    const navigation = router.events.pipe(filter((event) => event instanceof NavigationEnd)).subscribe(() => {
      if (this.drawer().nativeElement.open) this.drawer().nativeElement.close();
    });
    inject(DestroyRef).onDestroy(() => navigation.unsubscribe());
    // Past moments pause the live stream for the page, and the banner's height moves every sticky offset.
    effect(() => this.live.paused.set(this.time.active()));
    const root = document.documentElement;
    let observer: ResizeObserver | null = null;
    afterRenderEffect(() => {
      const row = this.asOfRow()?.nativeElement;
      observer?.disconnect();
      if (!row) {
        root.style.setProperty('--layout-as-of', '0px');
        delete root.dataset['asOf'];
        return;
      }
      root.dataset['asOf'] = '';
      observer = new ResizeObserver(() => root.style.setProperty('--layout-as-of', `${row.offsetHeight}px`));
      observer.observe(row);
    });
    inject(DestroyRef).onDestroy(() => {
      observer?.disconnect();
      root.style.removeProperty('--layout-as-of');
      delete root.dataset['asOf'];
    });
  }

  protected openDrawer(): void {
    this.drawer().nativeElement.showModal();
    this.drawerOpen.set(true);
  }

  /** The palette loads once the page is idle; Cmd or Ctrl and K reach it from then on. */
  protected openPalette(): void {
    this.paletteRequests.update((count) => count + 1);
  }

  protected backToNow(): void {
    this.time.backToNow();
  }

  protected showShortcuts(): void {
    this.shortcutList().open();
  }
}

const RAIL_KEY = 'baton.nav.rail';

/** Icons only: the reader's stored choice, else from 760 to 1099 px. The shell and its first-paint frame agree. */
export function railByDefault(): boolean {
  try {
    const stored = localStorage.getItem(RAIL_KEY);
    if (stored !== null) return stored === 'rail';
  } catch {
    // No storage: follow the width.
  }
  return matchMedia('(min-width: 760px) and (max-width: 1099px)').matches;
}

function storeRail(rail: boolean): void {
  const byWidth = matchMedia('(min-width: 760px) and (max-width: 1099px)').matches;
  try {
    if (rail === byWidth) localStorage.removeItem(RAIL_KEY);
    else localStorage.setItem(RAIL_KEY, rail ? 'rail' : 'open');
  } catch {
    // The choice lasts for this page only.
  }
}
