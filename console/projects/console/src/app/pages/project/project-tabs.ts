import {ChangeDetectionStrategy, Component, Directive, computed, effect, inject, input, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {Clock, READER_TIME_ZONE} from 'baton-ui';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';

export type ProjectTab = 'overview' | 'milestones' | 'members' | 'sources' | 'settings';

const TABS: readonly {readonly tab: ProjectTab; readonly label: string; readonly path: string | null}[] = [
  {tab: 'overview', label: 'Overview', path: null},
  {tab: 'milestones', label: 'Milestones', path: 'milestones'},
  {tab: 'members', label: 'Members', path: 'members'},
  {tab: 'sources', label: 'Sources', path: 'sources'},
  {tab: 'settings', label: 'Settings', path: 'settings'},
];

/** The page tabs of a project (DESIGN.md, Navigation): Overview, Milestones, Members, Sources and Settings. */
@Component({
  selector: 'bt-project-tabs',
  imports: [RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <nav class="tabs" aria-label="Project">
      @for (one of tabs; track one.tab) {
        <a [routerLink]="one.path ? [...base(), one.path] : base()" [attr.aria-current]="one.tab === current() ? 'page' : null">{{ one.label }}</a>
      }
    </nav>
  `,
})
export class ProjectTabs {
  readonly base = input.required<readonly string[]>();
  readonly current = input.required<ProjectTab>();
  protected readonly tabs = TABS;
}

/** What every project page knows: the project from its key in the address, the reader's role in it, and the time. */
@Directive()
export abstract class ProjectPageBase {
  readonly owner = input.required<string>();
  readonly repo = input.required<string>();
  protected readonly projects = inject(Projects);
  protected readonly session = inject(ConsoleSession);
  protected readonly clock = inject(Clock);
  protected readonly zone = inject(READER_TIME_ZONE);

  protected readonly key = computed(() => `${this.owner()}/${this.repo()}`);
  protected readonly project = computed(() => this.projects.byKey(this.key()) ?? null);
  protected readonly name = computed(() => this.project()?.name ?? this.key());
  protected readonly base = computed(() => ['/p', this.owner(), this.repo()]);
  protected readonly missing = computed(() => this.projects.loaded() && !this.project());
  /** Maintainers and admins change a project's milestones, members, sources and settings (R58.2). */
  protected readonly maintainer = computed(() => this.project()?.your_role === 'maintainer' || this.session.isAdmin());
  protected readonly archived = computed(() => this.project()?.status === 'archived');
  /** Due dates fall due in the project's time zone (R58.7). */
  protected readonly projectZone = computed(() => this.project()?.time_zone ?? 'Europe/Madrid');

  constructor() {
    effect(() => {
      const key = this.key();
      untracked(() => this.projects.follow(key));
    });
  }
}
