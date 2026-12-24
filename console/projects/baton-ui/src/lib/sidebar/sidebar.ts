import {ChangeDetectionStrategy, Component, DestroyRef, inject, input, model, signal} from '@angular/core';
import {NgTemplateOutlet} from '@angular/common';
import {NavigationEnd, Router, RouterLink} from '@angular/router';
import type {IconName} from '../../brand/icons';
import {Icon} from '../icon/icon';
import {initials} from '../identity/identity';

export interface NavItem {
  readonly label: string;
  readonly icon: IconName;
  readonly link: string | readonly string[];
  /** Current only on this exact address, not below it (a project's Overview). */
  readonly exact?: boolean;
  /** Query parameters the link keeps, such as the past moment of Live and History. */
  readonly queryParams?: Readonly<Record<string, string>> | null;
  /** A count badge, such as the inbox's open items. */
  readonly count?: number | null;
  /** What the count counts, read after the label: "3 waiting". */
  readonly countWords?: string;
  /** A muted word after the label, such as "Organization" after Acme in the foot. */
  readonly sub?: string;
}

/** The place the reader works in: a project, All projects, or the organization, with its own links. */
export interface NavPlace {
  readonly kind: 'project' | 'all' | 'org';
  /** The block's accessible name: "Project EU fee launch", "All projects", "Acme organization". */
  readonly label: string;
  readonly items: readonly NavItem[];
  /** The place is not known yet (nothing remembered and the projects still loading): a skeleton, never a guess. */
  readonly loading?: boolean;
}

/**
 * The sidebar in three zones (console.md, Navigation), told apart by their structure rather than by headings: the
 * reader's own area on the sidebar's background (their name, then Inbox, My work and My agents); the place block,
 * one framed surface whose top is the place switcher (projected as `[place-switch]`) and whose links are the place's
 * modules; and the foot, which leads to the other place. Each zone is a section with its accessible name. The
 * current link has the selected background, a semibold label and aria-current="page", never amber. As a 64 px rail
 * it keeps every link as an icon named for screen readers and in a tooltip.
 */
@Component({
  selector: 'nav[bt-sidebar]',
  imports: [Icon, NgTemplateOutlet, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="me" aria-label="You">
      <p class="me-who" [attr.data-tip]="rail() ? reader() : null"><span class="avatar" aria-hidden="true">{{ readerInitials() }}</span><span class="nav-label">{{ reader() }}</span></p>
      <ul class="nav-list">
        @for (item of mine(); track item.label) {
          <li><ng-container *ngTemplateOutlet="link; context: {$implicit: item}" /></li>
        }
      </ul>
    </section>
    <section class="place" [attr.data-kind]="place().kind" [attr.aria-label]="place().label" [attr.aria-busy]="place().loading || null">
      <ng-content select="[place-switch]" />
      <ul class="nav-list">
        @if (place().loading) {
          @for (bar of [1, 2, 3]; track bar) {
            <li class="nav-skeleton" aria-hidden="true"><span></span></li>
          }
        }
        @for (item of place().items; track item.label) {
          <li>
            <a [routerLink]="item.link" [queryParams]="item.queryParams ?? null" [attr.aria-current]="isCurrent(item) ? 'page' : null" [attr.data-tip]="rail() ? item.label : null">
              <bt-icon [name]="item.icon" [size]="20" />
              <span class="nav-label">{{ item.label }}</span>
            </a>
          </li>
        }
      </ul>
    </section>
    <div class="side-foot">
      @if (foot(); as item) {
        <a class="foot-link" [routerLink]="item.link" [attr.data-tip]="rail() ? item.label : null">
          <bt-icon [name]="item.icon" [size]="20" />
          <span class="nav-label">{{ item.label }}</span>
          @if (item.sub) {
            <span class="sub nav-label">{{ item.sub }}</span>
          }
        </a>
      }
      @if (collapsible()) {
        <button type="button" (click)="rail.set(!rail())" [attr.data-tip]="rail() ? 'Expand sidebar' : null">
          <bt-icon [name]="rail() ? 'panel-left-open' : 'panel-left-close'" [size]="20" />
          <span class="nav-label">{{ rail() ? 'Expand sidebar' : 'Collapse sidebar' }}</span>
        </button>
      }
    </div>

    <ng-template #link let-item>
      <a [routerLink]="item.link" [queryParams]="item.queryParams ?? null" [attr.aria-current]="isCurrent(item) ? 'page' : null" [attr.data-tip]="rail() ? item.label : null">
        <bt-icon [name]="item.icon" [size]="20" />
        <span class="nav-label">{{ item.label }}@if (item.count) {<span class="vh">, {{ item.countWords ?? item.count }}</span>}</span>
        @if (item.count) {
          <span class="count" aria-hidden="true">{{ item.count > 99 ? '99+' : item.count }}</span>
        }
      </a>
    </ng-template>
  `,
  host: {class: 'side mod', '[attr.data-rail]': "rail() ? '' : null"},
})
export class Sidebar {
  /** The reader's name, over their own links. */
  readonly reader = input('');
  readonly mine = input.required<readonly NavItem[]>();
  readonly place = input.required<NavPlace>();
  readonly foot = input<NavItem | null>(null);
  /** Icons only, 64 px. */
  readonly rail = model(false);
  /** Shows the collapse toggle; the phone's menu sheet has none. */
  readonly collapsible = input(true);

  private readonly router = inject(Router);
  private readonly url = signal(this.router.url);

  protected readonly readerInitials = () => initials(this.reader());

  constructor() {
    const subscription = this.router.events.subscribe((event) => {
      if (event instanceof NavigationEnd) this.url.set(event.urlAfterRedirects);
    });
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }

  protected isCurrent(item: NavItem): boolean {
    this.url();
    const tree = this.router.createUrlTree(typeof item.link === 'string' ? [item.link] : [...item.link]);
    return this.router.isActive(tree, {paths: item.exact ? 'exact' : 'subset', queryParams: 'ignored', fragment: 'ignored', matrixParams: 'ignored'});
  }
}
