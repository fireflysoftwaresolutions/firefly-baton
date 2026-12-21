import {ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, input, model, signal, untracked} from '@angular/core';
import {NavigationEnd, Router, RouterLink} from '@angular/router';
import type {IconName} from '../../brand/icons';
import {Icon} from '../icon/icon';

export interface NavItem {
  readonly label: string;
  readonly icon: IconName;
  readonly link: string | readonly string[];
  /** Current only on this exact address, not below it (a project's Overview). */
  readonly exact?: boolean;
  /** Query parameters the link keeps, such as the past moment of the board, the claims map and the trace. */
  readonly queryParams?: Readonly<Record<string, string>> | null;
  /** A count badge, such as the inbox's open items. */
  readonly count?: number | null;
  /** What the count counts, read after the label: "3 waiting". */
  readonly countWords?: string;
}

export interface NavGroup {
  readonly id: string;
  readonly heading: string;
  /** A disclosure button, remembered per browser; "Now" is not. */
  readonly collapsible?: boolean;
  /** Open the first time; the group of the current page always opens. */
  readonly openByDefault?: boolean;
  readonly items: readonly NavItem[];
}

const KEY = 'baton.nav.';

function stored(id: string): boolean | null {
  try {
    const value = localStorage.getItem(KEY + id);
    return value === null ? null : value === 'open';
  } catch {
    return null;
  }
}

function store(id: string, open: boolean): void {
  try {
    localStorage.setItem(KEY + id, open ? 'open' : 'closed');
  } catch {
    // A browser that keeps nothing still works: the group just opens again next time.
  }
}

/**
 * The sidebar (DESIGN.md, Navigation): groups in the order of a working day, project and organization headings as
 * disclosure buttons remembered per browser, the group of the current page always open. The current item has the
 * selected background, a semibold label and aria-current="page", never amber. As a 64 px rail it keeps every item
 * as an icon named for screen readers and in a tooltip, counts as small badges, and a line between groups. The
 * toggle at the bottom collapses and expands it.
 */
@Component({
  selector: 'nav[bt-sidebar]',
  imports: [Icon, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @for (group of groups(); track group.id) {
      <section class="nav-group" [attr.aria-labelledby]="'nav-h-' + group.id">
        @if (group.collapsible && !rail()) {
          <h2>
            <button class="nav-head" type="button" [id]="'nav-h-' + group.id" [attr.aria-expanded]="isOpen(group)" [attr.aria-controls]="'nav-l-' + group.id" (click)="toggle(group)">
              <span class="nav-label">{{ group.heading }}</span>
              <bt-icon name="chevron-down" />
            </button>
          </h2>
        } @else {
          <h2 class="nav-head" [id]="'nav-h-' + group.id"><span class="nav-label">{{ group.heading }}</span></h2>
        }
        <ul class="nav-list" [id]="'nav-l-' + group.id" [hidden]="!rail() && !isOpen(group)">
          @for (item of group.items; track item.label) {
            <li>
              <a [routerLink]="item.link" [queryParams]="item.queryParams ?? null" [attr.aria-current]="isCurrent(item) ? 'page' : null" [attr.data-tip]="rail() ? item.label : null">
                <bt-icon [name]="item.icon" [size]="20" />
                <span class="nav-label">{{ item.label }}@if (item.count) {<span class="vh">, {{ item.countWords ?? item.count }}</span>}</span>
                @if (item.count) {
                  <span class="count" aria-hidden="true">{{ item.count > 99 ? '99+' : item.count }}</span>
                }
              </a>
            </li>
          }
        </ul>
      </section>
    }
    @if (collapsible()) {
      <div class="side-foot">
        <button type="button" (click)="rail.set(!rail())" [attr.data-tip]="rail() ? 'Expand sidebar' : null">
          <bt-icon [name]="rail() ? 'panel-left-open' : 'panel-left-close'" [size]="20" />
          <span class="nav-label">{{ rail() ? 'Expand sidebar' : 'Collapse sidebar' }}</span>
        </button>
      </div>
    }
  `,
  host: {class: 'side', '[attr.data-rail]': "rail() ? '' : null"},
})
export class Sidebar {
  readonly groups = input.required<readonly NavGroup[]>();
  /** Icons only, 64 px. */
  readonly rail = model(false);
  /** Shows the collapse toggle; the phone's menu sheet has none. */
  readonly collapsible = input(true);

  private readonly router = inject(Router);
  private readonly url = signal(this.router.url);
  private readonly chosen = signal<ReadonlyMap<string, boolean>>(new Map());

  /** The group that holds the current page: it always opens. */
  private readonly currentGroup = computed(() => {
    this.url();
    return this.groups().find((group) => group.items.some((item) => this.isCurrent(item)))?.id ?? null;
  });

  constructor() {
    const subscription = this.router.events.subscribe((event) => {
      if (event instanceof NavigationEnd) this.url.set(event.urlAfterRedirects);
    });
    // Arriving on a page opens its group again, even if the reader closed it before.
    let handled: string | null = null;
    effect(() => {
      const url = this.url();
      untracked(() => {
        if (url === handled) return;
        handled = url;
        const current = this.currentGroup();
        if (!current || !this.chosen().has(current)) return;
        this.chosen.update((now) => {
          const next = new Map(now);
          next.delete(current);
          return next;
        });
      });
    });
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }

  protected isCurrent(item: NavItem): boolean {
    this.url();
    const tree = this.router.createUrlTree(typeof item.link === 'string' ? [item.link] : [...item.link]);
    return this.router.isActive(tree, {paths: item.exact ? 'exact' : 'subset', queryParams: 'ignored', fragment: 'ignored', matrixParams: 'ignored'});
  }

  protected isOpen(group: NavGroup): boolean {
    if (!group.collapsible) return true;
    const chosen = this.chosen().get(group.id);
    if (chosen !== undefined) return chosen;
    if (this.currentGroup() === group.id) return true;
    return stored(group.id) ?? group.openByDefault ?? true;
  }

  protected toggle(group: NavGroup): void {
    const open = !this.isOpen(group);
    store(group.id, open);
    this.chosen.update((now) => new Map(now).set(group.id, open));
  }
}
