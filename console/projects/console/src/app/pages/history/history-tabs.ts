import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';
import {RouterLink} from '@angular/router';
import {Icon} from 'baton-ui';
import {historyLink, standupLink} from '../../core/routes';

/**
 * History's two views (console.md, History: Standup; D930): Results, what the project produced and who made it, and
 * Standup, what each person did on one day. The sidebar's History opens Results.
 */
@Component({
  selector: 'bt-history-tabs',
  imports: [Icon, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <nav class="tabs" aria-label="Views of the past">
      <a [routerLink]="results()" [attr.aria-current]="current() === 'results' ? 'page' : null"><bt-icon name="chart-column" />Results</a>
      <a [routerLink]="standup()" [attr.aria-current]="current() === 'standup' ? 'page' : null"><bt-icon name="calendar-clock" />Standup</a>
    </nav>
  `,
})
export class HistoryTabs {
  /** The project's key; null in All projects. */
  readonly project = input<string | null>(null);
  readonly current = input.required<'results' | 'standup'>();
  protected readonly results = computed(() => historyLink(this.project()));
  protected readonly standup = computed(() => standupLink(this.project()));
}
