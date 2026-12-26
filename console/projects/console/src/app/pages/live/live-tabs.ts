import {ChangeDetectionStrategy, Component, computed, inject, input} from '@angular/core';
import {RouterLink} from '@angular/router';
import {Icon} from 'baton-ui';
import {inUseLink, liveLink} from '../../core/routes';
import {TimeControl} from '../../core/time-control';

/**
 * Live's two views of the same moment (console.md, Live; D263): People, who works and what each one holds, and In
 * use, the same moment read by document, dataset or path. Both keep a past moment. Counts show once known.
 */
@Component({
  selector: 'bt-live-tabs',
  imports: [Icon, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <nav class="tabs" aria-label="Views of now">
      <a [routerLink]="people()" [queryParams]="keep()" [attr.aria-current]="current() === 'people' ? 'page' : null"
        ><bt-icon name="users" />People@if (peopleCount() !== null) {<span class="count">{{ peopleCount() }}</span>}</a
      >
      <a [routerLink]="inUse()" [queryParams]="keep()" [attr.aria-current]="current() === 'in-use' ? 'page' : null"
        ><bt-icon name="folder-tree" />In use@if (inUseCount() !== null) {<span class="count">{{ inUseCount() }}</span>}</a
      >
    </nav>
  `,
})
export class LiveTabs {
  /** The project's key; null in All projects. */
  readonly project = input<string | null>(null);
  readonly current = input.required<'people' | 'in-use'>();
  readonly peopleCount = input<number | null>(null);
  readonly inUseCount = input<number | null>(null);
  private readonly time = inject(TimeControl);
  protected readonly people = computed(() => liveLink(this.project()));
  protected readonly inUse = computed(() => inUseLink(this.project()));
  protected readonly keep = computed(() => {
    const past = this.time.param();
    return past ? {as_of: past} : null;
  });
}
