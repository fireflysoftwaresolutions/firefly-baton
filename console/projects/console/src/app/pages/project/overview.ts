import {Component, DestroyRef, computed, effect, inject, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {CopyDetails, Banner, Meter, PageHeader, Skeleton, StateChip, chipFor, listOf, type Board, type Note, type ProjectOverview, type SourceBinding, type Trail, type WhoReport} from 'baton-ui';
import {BatonApi, toApiError, type ApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {ProjectPageBase} from './project-tabs';
import {acrossRows, liveRows, type AcrossRow} from '../live/live-model';
import {hasNote, noteSections} from './project-model';
import {atRisk, dateWords, dueWords, sourceKindWords, zoneWord} from './tabs-model';

const RETRY_MS = 10_000;
const KIND_ICON: Record<string, string> = {documents: 'library-big', corpus: 'book-marked', dataset: 'database', folder: 'folder-sync', git: 'folder-git-2', uri: 'link'};

interface Loaded {
  readonly report: ProjectOverview;
  readonly note: Note | null;
  readonly bindings: readonly SourceBinding[];
  readonly board: Board | null;
  /** Who works now, for Right now; null when it could not load. */
  readonly who: WhoReport | null;
}

/**
 * A project's Overview (console.md, Overview; D244): what the project is and where it stands, as its front page with
 * no tabs. The identity line says who owns it; three answers lead into the modules that own them (Where it stands
 * and In the way into Work, Right now into Live), then the handoff note. It lists no people and no work, and has
 * no primary action of its own.
 */
@Component({
  selector: 'bt-project-overview',
  imports: [CopyDetails, Banner, Meter, PageHeader, RouterLink, Skeleton, StateChip],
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
  /** The Overview's trail is its scope, with no ancestor page (console.md, Screen anatomy). */
  protected readonly scopeTrail: Trail = [{label: 'Project overview'}];
  protected readonly context = computed(() => {
    if (this.missing()) return `No project ${this.key()} that you can see`;
    if (this.denied()) return `${this.name()} is visible to its team only`;
    return 'Loading the overview…';
  });
  protected readonly chip = computed(() => {
    const project = this.record();
    return project ? chipFor('project', project.status) : null;
  });
  /** "Owned by the Payments team · Maintained by Lea Park · Due dates in Madrid time": the team owns a project. */
  protected readonly identity = computed(() => {
    const project = this.record();
    if (!project || this.denied()) return null;
    const team = /team$/i.test(project.team.name) ? project.team.name : `${project.team.name} team`;
    const leads = (project.team_leads ?? []).map((lead) => lead.display_name);
    return [`Owned by the ${team}`, leads.length ? `Maintained by ${listOf(leads)}` : null, `Due dates in ${zoneWord(this.projectZone())} time`].filter(Boolean).join(' · ');
  });
  /** Where it stands: the next open milestone, its meter and what is overdue in it. */
  protected readonly stands = computed(() => {
    const loaded = this.loaded();
    const open = (loaded?.report.milestones ?? []).filter((one) => one.state === 'open').sort((a, b) => (a.due_date ?? '9999').localeCompare(b.due_date ?? '9999'));
    const milestone = open[0] ?? null;
    if (!milestone) return {milestone: null, meta: 'No open milestone', overdue: null};
    const cards = (loaded?.board?.lanes ?? []).flatMap((lane) => lane.cells.flatMap((cell) => cell.cards));
    const late = cards.find((card) => card.overdue && card.milestone?.id === milestone.id);
    const overdue = milestone.overdue_items ? `${milestone.overdue_items} overdue${late ? `: ${late.title}` : ''}` : null;
    return {milestone, meta: `Next milestone: ${milestone.name}${milestone.due_date ? `, ${dateWords(milestone.due_date)}` : ''}`, overdue};
  });
  /** Right now: who works here, as Live counts them, and the first wait. */
  protected readonly rightNow = computed<AcrossRow | null>(() => {
    const loaded = this.loaded();
    const project = this.record();
    if (!loaded?.who || !project) return null;
    return acrossRows([project], liveRows(loaded.who), this.session.me()?.member.id ?? null)[0] ?? null;
  });
  /** In the way opens Work filtered to it. */
  protected readonly inTheWay = computed(() => {
    const risks = this.risks();
    if (risks.some((risk) => /blocked|waits/i.test(risk.rest))) return {blocked: 'true'};
    if (risks.some((risk) => /overdue/i.test(risk.rest))) return {overdue: 'true'};
    return null;
  });
  protected readonly noteMeta = computed(() => {
    const sections = this.sections();
    if (!sections.length) return 'No note yet';
    const latest = [...sections].sort((a, b) => b.section!.updated_at.localeCompare(a.section!.updated_at))[0];
    return `What the next person needs to know; ${this.author(latest)}, ${this.when(latest.section!.updated_at)}`;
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
  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);

  constructor() {
    super();
    effect(() => {
      const project = this.record();
      if (project) untracked(() => void this.load(project.id));
    });
    const subscription = this.live
      .on('note.', 'status.', 'item.', 'claim.', 'project.', 'milestone.')
      .pipe(debounceTime(400))
      .subscribe(() => {
        const project = this.record();
        if (project) void this.load(project.id, true);
      });
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  protected retry(): void {
    const project = this.record();
    if (project) void this.load(project.id);
  }

  private async load(projectId: string, quiet = false): Promise<void> {
    const generation = ++this.generation;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (!quiet) this.failure.set(null);
    try {
      const [report, note, bindings, board, who] = await Promise.all([
        firstValueFrom(this.api.get('/v1/reports/project-overview', {query: {project: projectId}})),
        firstValueFrom(this.api.get('/v1/projects/{projectId}/note', {path: {projectId}})).catch((error: unknown) => {
          if (toApiError(error).status === 404) return null;
          throw error;
        }),
        firstValueFrom(this.api.get('/v1/projects/{projectId}/sources', {path: {projectId}})).catch(() => [] as SourceBinding[]),
        firstValueFrom(this.api.get('/v1/board', {query: {project: projectId, by: 'person'}})).catch(() => null),
        firstValueFrom(this.api.get('/v1/reports/who', {query: {project: projectId}})).catch(() => null),
      ]);
      if (generation !== this.generation) return;
      this.loaded.set({report, note: note as Note | null, bindings, board, who: who as WhoReport | null});
      this.failure.set(null);
    } catch (error) {
      if (generation !== this.generation) return;
      const failure = toApiError(error);
      this.failure.set(failure);
      if (failure.status !== 403 && failure.status !== 404) this.retryTimer = setTimeout(() => this.retry(), RETRY_MS);
    }
  }

  /** "Dec 21 08:40" in the reader's time zone. */
  protected when(at: string): string {
    const date = new Date(at);
    const day = date.toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: this.zone});
    const time = date.toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit', timeZone: this.zone});
    return `${day} ${time}`;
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
