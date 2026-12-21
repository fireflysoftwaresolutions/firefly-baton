import {Component, DestroyRef, ElementRef, afterRenderEffect, computed, effect, inject, signal, viewChild} from '@angular/core';
import {NavigationEnd, Router, RouterLink, RouterOutlet} from '@angular/router';
import {filter} from 'rxjs';
import {Banner, Clock, Icon, SheetHost, clockWithSeconds, READER_TIME_ZONE} from 'baton-ui/core';

/** A date as the value of a datetime-local field, in the browser's local time. */
function toLocalInput(date: Date): string {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
}
import {InboxCount} from '../core/inbox-count';
import {LiveStream} from '../core/live-stream';
import {ConsoleSession} from '../core/session';
import {Projects} from '../core/projects';
import {ReadOnlyState} from '../core/read-only';
import {TimeControl} from '../core/time-control';
import {LiveStatus} from './live-status';
import {Nav} from './nav';
import {PersonMenu} from './person-menu';
import {ProjectSwitcher} from './project-switcher';
import {SearchBox} from './search-box';
import {SessionExpiry} from './session-expiry';
import {ShortcutList, Shortcuts} from './shortcuts';

/**
 * The console shell (console.md, the shell): header with the lockup, project switcher, search, live status, inbox
 * and person menu; the sidebar of three groups; the content; and on phones a menu sheet from the left.
 */
@Component({
  selector: 'bt-shell',
  imports: [Banner, Icon, LiveStatus, Nav, PersonMenu, ProjectSwitcher, RouterLink, RouterOutlet, SearchBox, SessionExpiry, ShortcutList],
  templateUrl: './shell.html',
  styleUrl: './shell.css',
})
export class Shell {
  protected readonly inbox = inject(InboxCount);
  protected readonly live = inject(LiveStream);
  protected readonly readOnly = inject(ReadOnlyState);
  protected readonly sheets = inject(SheetHost);
  protected readonly time = inject(TimeControl);
  protected readonly picking = signal(false);
  private readonly asOfRow = viewChild<ElementRef<HTMLElement>>('asOfRow');
  private readonly projects = inject(Projects);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly drawer = viewChild.required<ElementRef<HTMLDialogElement>>('drawer');
  private readonly searchDialog = viewChild.required<ElementRef<HTMLDialogElement>>('searchDialog');
  private readonly search = viewChild.required<SearchBox>('search');
  private readonly phoneSearch = viewChild.required<SearchBox>('phoneSearch');
  private readonly shortcutList = viewChild.required(ShortcutList);
  protected readonly drawerOpen = signal(false);
  protected readonly lastHeard = computed(() => {
    const heard = this.live.lastHeard();
    return heard ? clockWithSeconds(heard, this.zone) : null;
  });
  /** The picker's range: from the oldest moment the journal keeps to now, in the reader's local time. */
  protected readonly oldestLocal = computed(() => {
    const oldest = this.session.meta()?.journal?.oldest_as_of;
    return oldest ? toLocalInput(new Date(oldest)) : null;
  });
  protected readonly nowLocal = computed(() => toLocalInput(this.clock.now()));
  /** The project the past moment shows, for "This is how Payments looked then". */
  protected readonly projectName = computed(() => this.projects.current()?.name ?? 'the organization');
  protected readonly inboxLabel = computed(() =>
    this.inbox.known() && this.inbox.waiting() > 0 ? `Inbox, ${this.inbox.label()} waiting` : 'Inbox',
  );

  constructor() {
    const shortcuts = inject(Shortcuts);
    shortcuts.attach({
      focusSearch: () => (matchMedia('(max-width: 759.98px)').matches ? this.openSearch() : this.search().focus()),
      showList: () => this.shortcutList().open(),
    });
    this.live.connect();
    // Service information: the server clock for relative times and lease ends, and the organization's name.
    void this.session.ensureMeta();
    void this.projects.load();
    void this.inbox.refresh();
    const router = inject(Router);
    const navigation = router.events.pipe(filter((event) => event instanceof NavigationEnd)).subscribe(() => {
      if (this.drawer().nativeElement.open) this.drawer().nativeElement.close();
      if (this.searchDialog().nativeElement.open) this.searchDialog().nativeElement.close();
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

  protected openSearch(): void {
    this.searchDialog().nativeElement.showModal();
    queueMicrotask(() => this.phoneSearch().focus());
  }

  protected pickMoment(value: string): void {
    if (!value) return;
    this.picking.set(false);
    this.time.show(new Date(value).toISOString());
  }

  protected showShortcuts(): void {
    this.shortcutList().open();
  }
}
