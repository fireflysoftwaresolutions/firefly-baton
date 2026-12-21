import {Component, DestroyRef, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {
  Banner,
  Clock,
  Command,
  Empty,
  Markdown,
  READER_TIME_ZONE,
  StateChip,
  Time,
  agentOnDevice,
  chipFor,
  type Note,
  type Project,
  type Session,
  type SourceBinding,
  type WorkItem,
} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {PageHead} from '../../ui/page-head';
import {PRIORITY_LABELS, generatedLine, hasNote, liveLine, noteSections, overviewAnswer, sourceLine} from './project-model';

const RETRY_MS = 10_000;

interface Loaded {
  readonly project: Project;
  readonly note: Note | null;
  readonly bindings: readonly SourceBinding[];
  readonly now: readonly WorkItem[];
  readonly nowMore: boolean;
  readonly handoffsWaiting: number | null;
  /** The session that posted the latest status, for "Lea Park · Claude Code on lea-mbp · 10:30"; null when unknown. */
  readonly statusSession: Session | null;
}

/**
 * Project overview and handoff note (console.md): what the project is, where it stands, and what to know before
 * touching it. The note reads as a document; it is changed by agents and devkit, never in the console (R16.3).
 */
@Component({
  selector: 'bt-project-overview',
  imports: [Banner, Command, Empty, Markdown, PageHead, RouterLink, StateChip, Time],
  templateUrl: './overview.html',
  styleUrl: './overview.css',
})
export class ProjectOverviewPage {
  readonly owner = input.required<string>();
  readonly repo = input.required<string>();

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly live = inject(LiveStream);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);

  protected readonly key = computed(() => `${this.owner()}/${this.repo()}`);
  protected readonly known = computed(() => this.projects.byKey(this.key()) ?? null);
  protected readonly loaded = signal<Loaded | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly loading = signal(true);
  private generation = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;

  protected readonly project = computed(() => this.loaded()?.project ?? this.known());
  protected readonly statusAgent = computed(() => {
    const session = this.loaded()?.statusSession;
    return session ? agentOnDevice(session.agent, session.device) : null;
  });
  protected readonly name = computed(() => this.project()?.name ?? this.key());
  protected readonly missing = computed(() => this.projects.loaded() && !this.known());
  protected readonly denied = computed(() => this.failure()?.status === 403);
  protected readonly answer = computed(() => {
    const project = this.project();
    if (this.missing()) return `No project ${this.key()} that you can see.`;
    if (this.denied()) return `${this.name()} is visible to its team only.`;
    if (this.failure() && !this.loaded()) return `baton could not load ${this.name()}.`;
    if (!this.loaded() || !project) return `Loading ${this.name()}…`;
    return overviewAnswer(project, this.clock.now(), this.zone);
  });
  protected readonly statusChip = computed(() => chipFor('project', this.project()?.status));
  protected readonly priority = computed(() => {
    const project = this.project();
    return project ? PRIORITY_LABELS[project.priority] : null;
  });
  protected readonly archived = computed(() => this.project()?.status === 'archived');
  protected readonly live$ = computed(() => liveLine(this.loaded()?.note?.generated ?? this.loaded()?.project.generated, this.loaded()?.handoffsWaiting ?? null));
  protected readonly sections = computed(() => noteSections(this.loaded()?.note ?? null));
  protected readonly noteWritten = computed(() => hasNote(this.loaded()?.note ?? null));
  protected readonly generated = computed(() => {
    const loaded = this.loaded();
    return loaded ? generatedLine(loaded.project, loaded.note?.generated ?? loaded.project.generated) : null;
  });
  protected readonly base = computed(() => ['/p', this.owner(), this.repo()]);
  protected readonly commands = computed(() => Object.entries((this.project()?.commands ?? {}) as Record<string, string>));
  protected readonly sourceLine = sourceLine;
  protected readonly itemChip = (item: WorkItem) => chipFor('item', item.state);

  constructor() {
    effect(() => {
      const key = this.key();
      untracked(() => this.projects.follow(key));
    });
    effect(() => {
      const project = this.known();
      if (!project) {
        if (this.projects.loaded()) this.loading.set(false);
        return;
      }
      untracked(() => void this.load(project.id));
    });
    const subscription = this.live
      .on('note.', 'status.', 'item.', 'session.', 'claim.', 'handoff.', 'project.')
      .pipe(debounceTime(400))
      .subscribe(() => {
        const project = this.known();
        if (project) void this.load(project.id, true);
      });
    const reload = this.live.reloads.subscribe(() => {
      const project = this.known();
      if (project) void this.load(project.id, true).then(() => this.live.caughtUp());
    });
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      reload.unsubscribe();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  protected retry(): void {
    const project = this.known();
    if (project) void this.load(project.id);
  }

  private async load(projectId: string, quiet = false): Promise<void> {
    const generation = ++this.generation;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (!quiet) this.loading.set(true);
    try {
      const [project, note, bindings, now, handoffs] = await Promise.all([
        firstValueFrom(this.api.get('/v1/projects/{projectId}', {path: {projectId}})),
        firstValueFrom(this.api.get('/v1/projects/{projectId}/note', {path: {projectId}})).catch((error: unknown) => {
          if (toApiError(error).status === 404) return null;
          throw error;
        }),
        firstValueFrom(this.api.get('/v1/projects/{projectId}/sources', {path: {projectId}})).catch(() => [] as SourceBinding[]),
        firstValueFrom(this.api.get('/v1/items', {query: {project: projectId, bucket: 'now', limit: 10}})),
        firstValueFrom(this.api.get('/v1/handoffs', {query: {project: projectId, pending: true}}))
          .then((page) => page.items.length)
          .catch(() => null),
      ]);
      const statusSession = project.latest_status
        ? await firstValueFrom(this.api.get('/v1/sessions/{sessionId}', {path: {sessionId: project.latest_status.session}})).catch(() => null)
        : null;
      if (generation !== this.generation) return;
      this.loaded.set({project, note: note as Note | null, bindings, now: now.items, nowMore: now.next_cursor !== null, handoffsWaiting: handoffs, statusSession});
      this.failure.set(null);
    } catch (error) {
      if (generation !== this.generation) return;
      const failure = toApiError(error);
      this.failure.set(failure);
      if (failure.status !== 403 && failure.status !== 404) this.retryTimer = setTimeout(() => this.retry(), RETRY_MS);
    } finally {
      if (generation === this.generation) this.loading.set(false);
    }
  }
}
