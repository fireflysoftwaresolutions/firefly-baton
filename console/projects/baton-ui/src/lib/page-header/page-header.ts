import {NgComponentOutlet} from '@angular/common';
import {ChangeDetectionStrategy, Component, InjectionToken, computed, inject, input, type Type} from '@angular/core';
import {RouterLink} from '@angular/router';
import type {IconName} from '../../brand/icons';
import {Icon} from '../icon/icon';

/** One step of the trail: an ancestor page with its link, or the scope's name with its icon when there is none. */
export interface TrailStep {
  readonly label: string;
  readonly link?: string | readonly string[] | null;
  readonly queryParams?: Readonly<Record<string, string>> | null;
  readonly icon?: IconName;
  /** The name is still loading: a bar in the skeleton tone where it will be, with nothing to read or follow. */
  readonly pending?: boolean;
}
export type Trail = readonly TrailStep[];

/**
 * What the page header shows under its context line on phones (console.md, the shell): the console provides its
 * connection status, which leaves the header below 760 px.
 */
export const PAGE_HEADER_STATUS = new InjectionToken<Type<unknown>>('PAGE_HEADER_STATUS');

/**
 * The page header (console.md, Screen anatomy): the trail names the place (and the module, on an object page)
 * above the title; the title, once per page; one line of context in muted body text, cut rather than wrapped, or an
 * object's identity line in its place; and the page's controls on the right, first those that change the view, then
 * at most one primary button. The trail is a nav named Breadcrumbs holding an ordered list of ancestor links, the
 * separators drawn in CSS so screen readers skip them; a scope with no ancestor page is a plain label.
 *
 * `<header bt-page-header heading="Live" [trail]="[{label: 'EU fee launch', link: overview}]" context="…">…</header>`
 */
@Component({
  selector: 'header[bt-page-header]',
  imports: [Icon, NgComponentOutlet, RouterLink],
  template: `
    <div class="titles">
      @if (trail().length) {
        @if (linked()) {
          <nav class="trail" aria-label="Breadcrumbs">
            <ol>
              @for (step of trail(); track $index) {
                <!-- A step whose name is loading is no item yet: the list a screen reader hears has the others only. -->
                <li [attr.aria-hidden]="step.pending ? 'true' : null">
                  @if (step.pending) {
                    <span class="skel" aria-hidden="true"></span>
                  } @else if (step.link) {
                    <a [routerLink]="step.link" [queryParams]="step.queryParams ?? null">{{ step.label }}</a>
                  } @else {
                    <span>{{ step.label }}</span>
                  }
                </li>
              }
            </ol>
          </nav>
        } @else {
          <p class="trail">
            @for (step of trail(); track $index) {
              @if (step.pending) {
                <span class="skel" aria-hidden="true"></span>
              } @else {
                @if (step.icon) {
                  <bt-icon [name]="step.icon" [size]="14" />
                }
                <span>{{ step.label }}</span>
              }
            }
          </p>
        }
      }
      <h1 [id]="headingId()" tabindex="-1">{{ heading() }}</h1>
      <ng-content select="[identity]" />
      @if (context()) {
        <p class="context" [attr.role]="busy() ? 'status' : null">{{ context() }}</p>
      }
      <ng-content select="[context]" />
      @if (status) {
        <div class="phone-status"><ng-container *ngComponentOutlet="status" /></div>
      }
    </div>
    <div class="page-actions"><ng-content /></div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {class: 'page-head'},
})
export class PageHeader {
  readonly heading = input.required<string>();
  readonly context = input<string | null>(null);
  /** The place, and the module on an object page; empty for none. */
  readonly trail = input<Trail>([]);
  /** While the page loads: the context line is a polite status ("Loading the board…"). */
  readonly busy = input(false);
  readonly headingId = input('page-title');
  protected readonly status = inject(PAGE_HEADER_STATUS, {optional: true});
  protected readonly linked = computed(() => this.trail().some((step) => !!step.link));
}
