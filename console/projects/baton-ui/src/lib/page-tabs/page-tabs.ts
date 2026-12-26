import {ChangeDetectionStrategy, Component, ElementRef, afterRenderEffect, inject, input} from '@angular/core';
import {RouterLink} from '@angular/router';
import type {IconName} from '../../brand/icons';
import {Icon} from '../icon/icon';

export interface PageTab {
  readonly key: string;
  readonly label: string;
  readonly link: string | readonly string[];
  readonly icon?: IconName;
  /** The count badge, once known. */
  readonly count?: number | null;
}

/**
 * The views or pages of one module under its header (console.md, Screen anatomy): Work's Board, List, Plans and
 * Milestones; Project settings' five pages. A nav with its accessible name; the current one has aria-current="page".
 * Another object is never a tab: it is a link or a sheet.
 */
@Component({
  selector: 'bt-page-tabs',
  imports: [Icon, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <nav class="tabs" [attr.aria-label]="label()">
      @for (tab of tabs(); track tab.key) {
        <a [routerLink]="tab.link" [attr.aria-current]="tab.key === current() ? 'page' : null"
          >@if (tab.icon) {<bt-icon [name]="tab.icon" />}{{ tab.label }}@if (tab.count !== null && tab.count !== undefined) {<span class="count">{{ tab.count }}</span>}</a
        >
      }
    </nav>
  `,
})
export class PageTabs {
  /** The nav's name: "Views of the work", "Project settings". */
  readonly label = input.required<string>();
  readonly tabs = input.required<readonly PageTab[]>();
  readonly current = input.required<string>();

  constructor() {
    const host = inject<ElementRef<HTMLElement>>(ElementRef);
    // On a phone the tabs scroll sideways: the current one is brought into view, scrolling only the strip, never the
    // page, so the strip always shows where the reader is (WCAG 1.4.10).
    afterRenderEffect(() => {
      this.current();
      this.tabs();
      host.nativeElement.querySelector('[aria-current="page"]')?.scrollIntoView({block: 'nearest', inline: 'nearest', container: 'nearest'} as ScrollIntoViewOptions);
    });
  }
}
