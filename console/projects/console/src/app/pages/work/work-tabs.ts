import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';
import {PageTabs, type PageTab} from 'baton-ui';
import {workLink} from '../../core/routes';

export type WorkView = 'board' | 'list' | 'plans' | 'milestones';

/** Work's four views under one header (console.md, Work; D249): Board, List, Plans and Milestones. */
@Component({
  selector: 'bt-work-tabs',
  imports: [PageTabs],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<bt-page-tabs label="Views of the work" [tabs]="tabs()" [current]="current()" />`,
})
export class WorkTabs {
  readonly project = input.required<string>();
  readonly current = input.required<WorkView>();
  protected readonly tabs = computed<PageTab[]>(() => {
    const key = this.project();
    return [
      {key: 'board', label: 'Board', icon: 'square-kanban', link: workLink(key)},
      {key: 'list', label: 'List', icon: 'list', link: workLink(key, 'list')},
      {key: 'plans', label: 'Plans', icon: 'file-text', link: workLink(key, 'plans')},
      {key: 'milestones', label: 'Milestones', icon: 'milestone', link: workLink(key, 'milestones')},
    ];
  });
}
