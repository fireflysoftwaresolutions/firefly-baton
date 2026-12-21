import {Injectable, computed, inject, signal} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import type {Project} from 'baton-ui/core';
import {ApiError, BatonApi, toApiError} from './api';
import {Preferences} from './preferences';

const PAGE = 200;

/** Projects by the reader's role in them (maintainer, contributor, viewer), then active ones, then by name. */
export function projectOrder(a: Project, b: Project): number {
  const own = (project: Project) => ({maintainer: 0, contributor: 1, viewer: 2})[project.your_role];
  const active = (project: Project) => (project.status === 'active' ? 0 : project.status === 'archived' ? 2 : 1);
  return own(a) - own(b) || active(a) - active(b) || a.name.localeCompare(b.name) || a.key.localeCompare(b.key);
}

/**
 * The projects the reader can see and the one the Project group shows. The current project follows the URL
 * (`/p/acme/payments/…`); elsewhere it is the last one this browser used, or the reader's first active project.
 */
@Injectable({providedIn: 'root'})
export class Projects {
  private readonly api = inject(BatonApi);
  private readonly preferences = inject(Preferences);
  private readonly list = signal<readonly Project[] | null>(null);
  private readonly failure = signal<ApiError | null>(null);
  private readonly routeKey = signal<string | null>(null);
  private loading: Promise<void> | null = null;

  readonly all = computed(() => [...(this.list() ?? [])].sort(projectOrder));
  readonly loaded = computed(() => this.list() !== null);
  readonly error = this.failure.asReadonly();

  /** The project the console shows now. */
  readonly current = computed<Project | null>(() => {
    const projects = this.all();
    const wanted = this.routeKey() ?? this.preferences.lastProject();
    return (
      projects.find((project) => project.key === wanted) ??
      projects.find((project) => project.your_role !== 'viewer' && project.status === 'active') ??
      projects.find((project) => project.status === 'active') ??
      projects[0] ??
      null
    );
  });

  load(force = false): Promise<void> {
    if (this.loading && !force) return this.loading;
    this.loading = (async () => {
      try {
        const projects: Project[] = [];
        let cursor: string | undefined;
        do {
          const page = await firstValueFrom(this.api.get('/v1/projects', {query: {limit: PAGE, cursor}}));
          projects.push(...page.items);
          cursor = page.next_cursor ?? undefined;
        } while (cursor);
        this.list.set(projects);
        this.failure.set(null);
      } catch (error) {
        this.failure.set(toApiError(error));
        this.loading = null;
      }
    })();
    return this.loading;
  }

  /** The route names a project by its key; remember it for this browser. */
  follow(key: string | null): void {
    this.routeKey.set(key);
    if (key) this.preferences.lastProject.set(key);
  }

  byKey(key: string): Project | undefined {
    return this.all().find((project) => project.key === key);
  }

  byId(id: string): Project | undefined {
    return this.all().find((project) => project.id === id);
  }
}
