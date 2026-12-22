import {Component, DestroyRef, computed, effect, inject, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {AgentMark, Avatar, Banner, Icon, Meter, PageHeader, Rows, Skeleton, Time, type Board, type Note, type ProjectOverview, type SourceBinding} from 'baton-ui';
import {BatonApi, toApiError, type ApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {ProjectPageBase, ProjectTabs} from './project-tabs';
import {hasNote, noteSections} from './project-model';
import {atRisk, dueWords, sourceKindWords, zoneWord} from './tabs-model';

const RETRY_MS = 10_000;
const KIND_ICON: Record<string, string> = {documents: 'library-big', corpus: 'book-marked', dataset: 'database', folder: 'folder-sync', git: 'folder-git-2', uri: 'link'};

interface Loaded {
  readonly report: ProjectOverview;
  readonly note: Note | null;
  readonly bindings: readonly SourceBinding[];
  readonly board: Board | null;
}

interface WhoRow {
  readonly key: string;
  readonly name: string;
  readonly agent: string | null;
  readonly now: string;
  readonly warn: 'blocked' | 'away' | null;
  readonly open: string;
}

/**
 * A project's overview (console.md, Project pages): what it is, where its work lives and where it stands. On the
 * grid: its milestones with meters, who works on what in name order, and the handoff note as a document; beside
 * them what puts it at risk and where the work lives. No primary action.
 */
@Component({
  selector: 'bt-project-overview',
  imports: [AgentMark, Avatar, Banner, Icon, Meter, PageHeader, ProjectTabs, RouterLink, Rows, Skeleton, Time],
  styleUrl: '../../../../../baton-ui/src/styles/screens/projects.css',
  templateUrl: './overview.html',
})
export class ProjectOverviewPage extends ProjectPageBase {
  private readonly api = inject(BatonApi);
  private readonly live = inject(LiveStream);
  protected readonly loaded = signal<Loaded | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  private generation = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;

  protected readonly denied = computed(() => this.failure()?.status === 403);
  protected readonly context = computed(() => {
    const project = this.project();
    if (this.missing()) return `No project ${this.key()} that you can see`;
    if (this.denied()) return `${this.name()} is visible to its team only`;
    if (!project) return 'Loading the overview…';
    if (project.archived) return `Archived on ${new Date(project.archived.at).toLocaleDateString('en-US', {month: 'short', day: 'numeric'})} by ${project.archived.by.member?.display_name ?? 'someone'}; read-only`;
    const status = project.status === 'active' ? 'active' : project.status;
    return `The ${project.team.name} team’s project, ${status}, due dates in ${zoneWord(this.projectZone())} time`;
  });
  /** A project with no note and no source starts by saying where its work lives. */
  protected readonly isNew = computed(() => {
    const loaded = this.loaded();
    return !!loaded && !loaded.bindings.length && !hasNote(loaded.note) && !loaded.report.milestones.length;
  });
  protected readonly sections = computed(() => noteSections(this.loaded()?.note ?? null).filter((entry) => entry.section && entry.section.text.text.trim()));
  protected readonly risks = computed(() => {
    const board = this.loaded()?.board;
    return board ? atRisk(board) : [];
  });
  protected readonly who = computed<WhoRow[]>(() => {
    const loaded = this.loaded();
    if (!loaded) return [];
    const cards = (loaded.board?.lanes ?? []).flatMap((lane) => lane.cells.flatMap((cell) => cell.cards.map((card) => ({card}))));
    const rows: WhoRow[] = [];
    const nobody = cards.filter(({card}) => !card.responsible && card.state !== 'done' && card.state !== 'canceled');
    const steps = loaded.report.unassigned_steps;
    if (nobody.length || steps) {
      const titles = nobody.slice(0, 1).map(({card}) => card.title);
      const rest = [titles.join(''), steps ? `${steps} ${steps === 1 ? 'step' : 'steps'} of runs` : ''].filter(Boolean);
      rows.push({key: 'nobody', name: 'Nobody yet', agent: null, now: rest.join(', and '), warn: null, open: [nobody.length ? `${nobody.length} ${nobody.length === 1 ? 'item' : 'items'}` : '', steps ? `${steps} ${steps === 1 ? 'step' : 'steps'}` : ''].filter(Boolean).join(', ')});
    }
    for (const person of loaded.report.open_by_person) {
      const own = cards.filter(({card}) => card.responsible?.member?.id === person.person.id && card.responsible?.kind !== 'team');
      const away = own.find(({card}) => card.responsible?.away_until)?.card.responsible?.away_until ?? null;
      const blocked = own.find(({card}) => card.state === 'blocked')?.card;
      const doing = own.find(({card}) => card.state === 'in_progress')?.card ?? own.find(({card}) => card.state === 'in_review')?.card ?? own[0]?.card;
      const steps = doing?.steps ? `, step ${doing.steps.done + 1} of ${doing.steps.counted}` : '';
      let now = doing ? `${doing.title}${steps}` : 'Nothing in progress';
      let warn: WhoRow['warn'] = null;
      if (away) {
        now = `Away until ${new Date(`${away}T12:00:00Z`).toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC'})}`;
        warn = 'away';
      } else if (blocked && blocked === doing) {
        now = `${blocked.title}, blocked`;
        warn = 'blocked';
      }
      rows.push({
        key: person.person.id,
        name: person.person.display_name,
        agent: person.agents[0]?.agent.label ?? null,
        now,
        warn,
        open: `${person.items} ${person.items === 1 ? 'item' : 'items'}`,
      });
    }
    return rows;
  });
  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);

  constructor() {
    super();
    effect(() => {
      const project = this.project();
      if (project) untracked(() => void this.load(project.id));
    });
    const subscription = this.live
      .on('note.', 'status.', 'item.', 'claim.', 'project.', 'milestone.')
      .pipe(debounceTime(400))
      .subscribe(() => {
        const project = this.project();
        if (project) void this.load(project.id, true);
      });
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  protected retry(): void {
    const project = this.project();
    if (project) void this.load(project.id);
  }

  private async load(projectId: string, quiet = false): Promise<void> {
    const generation = ++this.generation;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (!quiet) this.failure.set(null);
    try {
      const [report, note, bindings, board] = await Promise.all([
        firstValueFrom(this.api.get('/v1/reports/project-overview', {query: {project: projectId}})),
        firstValueFrom(this.api.get('/v1/projects/{projectId}/note', {path: {projectId}})).catch((error: unknown) => {
          if (toApiError(error).status === 404) return null;
          throw error;
        }),
        firstValueFrom(this.api.get('/v1/projects/{projectId}/sources', {path: {projectId}})).catch(() => [] as SourceBinding[]),
        firstValueFrom(this.api.get('/v1/board', {query: {project: projectId, by: 'person'}})).catch(() => null),
      ]);
      if (generation !== this.generation) return;
      this.loaded.set({report, note: note as Note | null, bindings, board});
      this.failure.set(null);
    } catch (error) {
      if (generation !== this.generation) return;
      const failure = toApiError(error);
      this.failure.set(failure);
      if (failure.status !== 403 && failure.status !== 404) this.retryTimer = setTimeout(() => this.retry(), RETRY_MS);
    }
  }

  protected archivedOn(at: string): string {
    return new Date(at).toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: this.zone});
  }

  protected due(date: string | null | undefined): string {
    return date ? dueWords(date, this.clock.now(), this.zone, this.projectZone()) : 'No due date';
  }

  protected kind(binding: SourceBinding): string {
    return sourceKindWords(binding.source);
  }

  protected icon(binding: SourceBinding) {
    return (KIND_ICON[binding.source.kind] ?? 'link') as never;
  }

  protected author(entry: ReturnType<typeof noteSections>[number]): string {
    return entry.section?.updated_by?.member?.display_name ?? entry.section?.text.author?.display_name ?? 'Someone outside baton';
  }

  protected agentOf(entry: ReturnType<typeof noteSections>[number]): string | null {
    return entry.section?.updated_by?.agent?.label ?? null;
  }
}
