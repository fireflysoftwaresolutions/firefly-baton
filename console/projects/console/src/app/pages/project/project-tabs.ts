import {Directive, computed, inject, input} from '@angular/core';
import {Clock, READER_TIME_ZONE, type Trail} from 'baton-ui';
import {Projects} from '../../core/projects';
import {projectLink} from '../../core/routes';
import {ConsoleSession} from '../../core/session';

/** The header's line for a project address that cannot be used, or null when it can. */
export function unavailableLine(unavailable: 'missing' | 'failed' | null, key: string): string | null {
  if (unavailable === 'missing') return `No project ${key} that you can see`;
  return unavailable === 'failed' ? 'baton could not load your projects' : null;
}

/** What every project page knows: the project from its key in the address, the reader's role in it, and the time. */
@Directive()
export abstract class ProjectPageBase {
  readonly org = input.required<string>();
  readonly project = input.required<string>();
  protected readonly projects = inject(Projects);
  protected readonly session = inject(ConsoleSession);
  protected readonly clock = inject(Clock);
  protected readonly zone = inject(READER_TIME_ZONE);

  protected readonly key = computed(() => `${this.org()}/${this.project()}`);
  protected readonly record = computed(() => this.projects.byKey(this.key()) ?? null);
  /** The project's name in sentences; "this project" while the list loads, never its address word. */
  protected readonly name = computed(() => this.record()?.name ?? this.projects.knownName(this.key()) ?? 'this project');
  /** The project's Overview, and the trail every page of the project starts with. */
  protected readonly base = computed(() => projectLink(this.key()));
  protected readonly trail = computed<Trail>(() => [this.projects.trailStep(this.key())]);
  protected readonly link = (...rest: string[]) => projectLink(this.key(), ...rest);
  protected readonly missing = computed(() => this.projects.loaded() && !this.record());
  /** An address naming no project the reader can see, or a project list that did not load: the page reads nothing. */
  protected readonly unavailable = computed(() => {
    const kind = this.projects.scopeOf(this.key()).kind;
    return kind === 'missing' || kind === 'failed' ? kind : null;
  });
  /** The header's line for such an address. */
  protected readonly unavailableContext = computed(() => unavailableLine(this.unavailable(), this.key()));
  /** Maintainers and admins change a project's milestones, members, sources and settings (R58.2). */
  protected readonly maintainer = computed(() => this.record()?.your_role === 'maintainer' || this.session.isAdmin());
  protected readonly archived = computed(() => this.record()?.status === 'archived');
  /** Due dates fall due in the project's time zone (R58.7). */
  protected readonly projectZone = computed(() => this.record()?.time_zone ?? 'Europe/Madrid');
}
