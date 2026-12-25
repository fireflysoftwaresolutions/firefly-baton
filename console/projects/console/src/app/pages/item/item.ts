import {ViewportScroller} from '@angular/common';
import {Component, DestroyRef, Injector, afterNextRender, afterRenderEffect, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {
  BusyButton,
  CopyDetails,
  AgentMark,
  AttributionLine,
  Avatar,
  Banner,
  Clock,
  Empty,
  Icon,
  LiveAnnouncer,
  PageTabs,
  READER_TIME_ZONE,
  ReasonDialog,
  STATES,
  StateChip,
  TeamMark,
  Term,
  Time,
  Toasts,
  agentOnDevice,
  chipFor,
  count,
  listOf,
  problemSlug,
  said,
  saidFor,
  resultTitle,
  type Activity,
  type ChangelogEntry,
  type Comment,
  type Dependency,
  type Result,
  type Said,
  type Session,
  type PageTab,
  type MemberRef,
  type WorkItem,
  type Trail,
} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {MentionComposer, type MentionCandidate} from '../../ui/mention-composer';
import {MentionText} from '../../ui/mention-text';
import {PageHead} from '../../ui/page-head';
import {TimeControlButton} from '../../ui/time-control';
import {ItemLines} from './item-lines';
import {ItemRun} from './item-run';
import {dateLabel} from '../items/items-model';
import {typeIcon} from '../definitions/definitions-model';
import {
  DESCRIPTION_SECTIONS,
  PRIORITY_WORDS,
  changeWords,
  closedLine,
  criteriaSummary,
  criterionParts,
  estimateText,
  lockLine,
  SPENT_RULE,
  spentLine,
  typeWord,
} from './item-model';
import {pageTitle} from '../../core/page-title';
import {historyLink, projectLink} from '../../core/routes';

const RETRY_MS = 10_000;

export type ItemTab = 'details' | 'run' | 'changes';
const MAX_DEPTH = 5;

interface Loaded {
  readonly item: WorkItem;
  readonly parents: readonly WorkItem[];
  readonly children: readonly WorkItem[];
  readonly blockers: readonly {readonly dependency: Dependency; readonly item: WorkItem | null}[];
  readonly activities: readonly Activity[];
  readonly sessions: ReadonlyMap<string, Session>;
  readonly results: readonly Result[];
  /** The plan's default accountable, read only when the item has none of its own. */
  readonly planDefault: MemberRef | null;
}

/** One row of Work and results: a session's activity, or a result it recorded. */
type WorkRow = {readonly key: string; readonly activity: Activity; readonly result?: never} | {readonly key: string; readonly result: Result; readonly activity?: never};

/**
 * A work item (console.md, Work item): what this piece of work is, who does it, and how far it is. What it is and its
 * done-when criteria, the work and results of its sessions and the comments on the main column; who does what and
 * its details beside them; its changes in a side sheet. Comments with mentions, editing and deleting one's own, and
 * watching are the only changes the console makes here (D42); the item itself changes through the CLI and agents.
 */
@Component({
  selector: 'bt-item-page',
  imports: [BusyButton, CopyDetails, AgentMark, AttributionLine, Avatar, Banner, Empty, Icon, ItemLines, ItemRun, MentionComposer, MentionText, PageHead, PageTabs, ReasonDialog, RouterLink, StateChip, TeamMark, Term, Time, TimeControlButton],
  templateUrl: './item.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/item.css',
})
export class ItemPage {
  protected readonly historyOf = historyLink;
  protected readonly workOf = (key: string) => projectLink(key, 'work');
  readonly id = input.required<string>();
  /** Route data: which of the item's three tabs (D421). */
  readonly tab = input<ItemTab>('details');
  /** The run /runs/:run names, shown in the Run tab instead of the item's latest. */
  readonly run = input<string | null>(null);
  /** ?step=8: the Run tab opens that step and moves focus to it. */
  readonly step = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  private readonly live = inject(LiveStream);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly injector = inject(Injector);
  private readonly router = inject(Router);
  private readonly scroller = inject(ViewportScroller);
  /** The item whose comments last rendered, so a link's anchor is reached once for each item. */
  private commentsRenderedFor: string | null = null;
  /** A past moment the reader looks at: reads ask for it, and the page offers no action (R51.7). */
  protected readonly time = inject(TimeControl);
  private readonly composer = viewChild<MentionComposer>('composer');
  private readonly editor = viewChild<MentionComposer>('editor');
  private readonly deleteDialog = viewChild<ReasonDialog>('deleteDialog');

  protected readonly loaded = signal<Loaded | null>(null);
  protected readonly comments = signal<readonly Comment[] | null>(null);
  protected readonly commentsFailed = signal<ApiError | null>(null);
  protected readonly changelog = signal<readonly ChangelogEntry[] | null>(null);
  protected readonly candidates = signal<readonly MentionCandidate[]>([]);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly loading = signal(true);
  protected readonly posting = signal(false);
  protected readonly postError = signal<string | Said | null>(null);
  protected readonly editing = signal<string | null>(null);
  protected readonly editError = signal<string | Said | null>(null);
  protected readonly deleting = signal<Comment | null>(null);
  protected readonly deleteError = signal<string | Said | null>(null);
  protected readonly watchBusy = signal(false);
  protected readonly watchError = signal<Said | null>(null);
  private generation = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private postKey = newIdempotencyKey();

  protected readonly item = computed(() => this.loaded()?.item ?? null);
  /** Details, Run and Changes, each a route; the Run tab shows on every item, so the tabs never jump. */
  protected readonly tabs = computed<PageTab[]>(() => [
    {key: 'details', label: 'Details', link: ['/items', this.item()?.id ?? this.id()]},
    {key: 'run', label: 'Run', link: ['/items', this.item()?.id ?? this.id(), 'run']},
    {key: 'changes', label: 'Changes', link: ['/items', this.item()?.id ?? this.id(), 'changes']},
  ]);
  protected readonly stepNumber = computed(() => {
    const number = Number(this.step());
    return Number.isInteger(number) && number > 0 ? number : null;
  });
  /** "github.com/", "acme/", … so a long address wraps after a slash, never inside a name or a number. */
  protected readonly slashParts = (text: string) => text.split(/(?<=\/)/);
  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  protected readonly notFound = computed(() => this.failure()?.status === 404);
  protected readonly denied = computed(() => this.failure()?.status === 403);
  /** An object page's trail: the place, then the module (console.md, Screen anatomy). */
  protected readonly trail = computed<Trail>(() => {
    const key = this.item()?.project?.key;
    return key ? [this.projects.trailStep(key), {label: 'Work', link: projectLink(key, 'work')}] : [];
  });
  protected readonly project = computed(() => {
    const item = this.item();
    return item?.project ? this.projects.byKey(item.project.key) ?? null : null;
  });
  protected readonly projectName = computed(() => this.project()?.name ?? this.item()?.project?.key ?? 'this project');
  protected readonly heading = computed(() => {
    if (this.notFound()) return 'Item not found';
    return this.item()?.title ?? this.id();
  });
  protected readonly closed = computed(() => {
    const item = this.item();
    return item ? closedLine(item, this.clock.now(), this.zone) : null;
  });
  protected readonly closedReason = computed(() => {
    const entries = this.changelog() ?? [];
    return entries.find((entry) => entry.type === 'item.transitioned' && entry.reason)?.reason?.text ?? null;
  });
  protected readonly answer = computed(() => {
    if (this.notFound()) return `No item ${this.id()} in your projects. Check the id; ids never change once given.`;
    if (this.denied()) return 'This item is in a project you cannot see.';
    if (this.failure() && !this.loaded()) return 'baton could not load this item.';
    const item = this.item();
    if (!item) return `Loading ${this.id()}…`;
    // The identity line says what the item is and where it stands; the lock follows only while someone holds it.
    return this.closed() ?? lockLine(item, this.readerId(), this.clock.now(), this.zone) ?? '';
  });
  protected readonly typeIcon = computed(() => typeIcon({key: this.item()?.type ?? ''}));
  /** "Ana Ruiz with Claude", "Ana Ruiz", "Payments team" or "Nobody yet": who has the item, the person first. */
  protected readonly holderWords = computed(() => {
    const assignee = this.item()?.assignee;
    if (assignee?.member && assignee.agent) return `${assignee.member.display_name} with ${assignee.agent.label ?? 'an agent'}`;
    if (assignee?.member) return assignee.member.display_name;
    if (assignee?.team) return `${assignee.team.name} team`;
    return 'Nobody yet';
  });
  protected readonly stateChip = computed(() => chipFor('item', this.item()?.state));
  protected readonly bucketChip = computed(() => {
    const item = this.item();
    return item && item.state !== 'done' && item.state !== 'canceled' ? {group: 'buckets' as const, state: item.bucket} : null;
  });
  protected readonly typeWord = computed(() => (this.item() ? typeWord(this.item()!.type) : ''));
  protected readonly priorityWord = computed(() => (this.item() ? PRIORITY_WORDS[this.item()!.priority] : ''));
  protected readonly sections = computed(() => {
    const description = this.item()?.description ?? {};
    return DESCRIPTION_SECTIONS.map((section) => ({...section, text: description[section.key] ?? null})).filter((section) => section.text && section.text.text.trim());
  });
  /** Who wrote the description, named once above it (principle 7). */
  protected readonly describedBy = computed(() => {
    const authors = new Set(this.sections().map((section) => section.text?.author?.display_name ?? 'Someone outside baton'));
    return authors.size ? [...authors].join(', ') : null;
  });
  protected readonly criteria = computed(() => this.item()?.criteria ?? []);
  /** The run's close rule, shown in Done when for an item with no criteria of its own. */
  protected readonly runRule = signal<readonly string[]>([]);
  protected readonly rulePlaybook = signal<string | null>(null);
  protected setRule(rule: {readonly needs: readonly string[]; readonly playbook: string | null}): void {
    this.runRule.set(rule.needs);
    this.rulePlaybook.set(rule.playbook);
  }
  protected readonly criteriaDone = computed(() => criteriaSummary(this.criteria()));
  protected readonly due = computed(() => {
    const item = this.item();
    return item?.due_date ? dateLabel(item.due_date, this.clock.now()) : null;
  });
  protected readonly estimate = computed(() => estimateText(this.item()?.estimate_minutes));
  protected readonly spent = computed(() => {
    const item = this.item();
    return item ? spentLine(item) : null;
  });
  protected readonly spentRule = SPENT_RULE;
  protected readonly lockedByOther = computed(() => {
    const lock = this.item()?.lock;
    return !!lock && lock.holder.id !== this.readerId();
  });
  protected readonly resultsByActivity = computed(() => {
    const loaded = this.loaded();
    const map = new Map<string | null, Result[]>();
    for (const result of loaded?.results ?? []) map.set(result.activity ?? null, [...(map.get(result.activity ?? null) ?? []), result]);
    return map;
  });
  protected readonly editCommand = computed(() => `baton task edit ${this.id()}`);
  protected readonly criterionParts = criterionParts;
  protected readonly changeWords = changeWords;
  protected readonly chip = (item: WorkItem) => chipFor('item', item.state);
  protected readonly chipFor = (state: WorkItem['state']) => chipFor('item', state);
  protected readonly activityChip = (activity: Activity) => chipFor('activity', activity.state);
  protected readonly resultChip = (result: Result) => chipFor('result', result.state);

  constructor() {
    pageTitle(() => this.item()?.title);
    effect(() => {
      const id = this.id();
      this.time.param();
      untracked(() => {
        this.loaded.set(null);
        this.comments.set(null);
        this.changelog.set(null);
        this.failure.set(null);
        void this.load(id);
      });
    });
    effect(() => {
      const key = this.item()?.project?.key;
      if (key) untracked(() => this.projects.follow(key));
    });
    // The router scrolls to a link's anchor a frame after the navigation ends, before the item and its comments have
    // loaded, so a link to a comment from the inbox, the search or a fresh load found nothing to scroll to: the page
    // scrolls to the address's anchor once the item's comments have rendered. Comments read again after a post, an
    // edit or a live event leave the reader where they are.
    afterRenderEffect(() => {
      if (!this.comments()) return;
      const id = this.id();
      if (id === this.commentsRenderedFor) return;
      this.commentsRenderedFor = id;
      const anchor = this.router.parseUrl(this.router.url).fragment;
      if (anchor) this.scroller.scrollToAnchor(anchor);
    });
    const subscription = this.live
      .on('item.', 'comment.', 'activity.', 'result.', 'approval.')
      .pipe(debounceTime(400))
      .subscribe(() => {
        // A past moment does not change; only the present follows the live stream.
        if (!this.time.active()) void this.load(this.id(), true);
      });
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
    void this.loadCandidates();
  }

  protected retry(): void {
    void this.load(this.id());
  }

  private async load(id: string, quiet = false): Promise<void> {
    const generation = ++this.generation;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (!quiet) this.loading.set(true);
    try {
      const as_of = this.time.param();
      const item = await firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId: id}, query: {as_of}}));
      const path = {itemId: id};
      const [parents, children, dependencies, activities, results] = await Promise.all([
        this.parentsOf(item),
        firstValueFrom(this.api.get('/v1/items/{itemId}/children', {path})).then((page) => page.items).catch(() => [] as WorkItem[]),
        firstValueFrom(this.api.get('/v1/items/{itemId}/dependencies', {path}))
          .then((answer) => (Array.isArray(answer) ? answer : answer.blocked_by))
          .catch(() => [] as Dependency[]),
        firstValueFrom(this.api.get('/v1/activities', {query: {item: id, limit: 50}})).then((page) => page.items).catch(() => [] as Activity[]),
        firstValueFrom(this.api.get('/v1/results', {query: {item: id, limit: 50}})).then((page) => page.items).catch(() => [] as Result[]),
      ]);
      const blockers = await Promise.all(
        dependencies.map(async (dependency) => ({
          dependency,
          item: await firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId: dependency.blocker}})).catch(() => null),
        })),
      );
      const sessionIds = [...new Set(activities.map((activity) => activity.session))];
      const sessions = new Map<string, Session>();
      await Promise.all(
        sessionIds.map(async (sessionId) => {
          const found = await firstValueFrom(this.api.get('/v1/sessions/{sessionId}', {path: {sessionId}})).catch(() => null);
          if (found) sessions.set(sessionId, found);
        }),
      );
      // Without an accountable of its own, an item in a plan answers to the plan's default, as the plan says (console.md).
      const planDefault = item.plan && !item.accountable ? await firstValueFrom(this.api.get('/v1/plans/{planId}', {path: {planId: item.plan.id}})).then((plan) => plan.settings?.default_accountable ?? null).catch(() => null) : null;
      if (generation !== this.generation) return;
      this.loaded.set({item, parents, children, blockers, activities, sessions, results, planDefault});
      this.failure.set(null);
      void this.loadComments(id);
      void this.loadChangelog(id);
    } catch (error) {
      if (generation !== this.generation) return;
      const failure = toApiError(error);
      this.failure.set(failure);
      if (failure.status !== 403 && failure.status !== 404) this.retryTimer = setTimeout(() => this.retry(), RETRY_MS);
    } finally {
      if (generation === this.generation) this.loading.set(false);
    }
  }

  /** The parents of an item, nearest last, at most 5 levels (R25.2). */
  private async parentsOf(item: WorkItem): Promise<WorkItem[]> {
    const chain: WorkItem[] = [];
    let parent = item.parent;
    while (parent && chain.length < MAX_DEPTH) {
      const found = await firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId: parent}})).catch(() => null);
      if (!found) break;
      chain.unshift(found);
      parent = found.parent;
    }
    return chain;
  }

  private async loadComments(id: string): Promise<void> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/items/{itemId}/comments', {path: {itemId: id}, query: {limit: 200, as_of: this.time.param()}}));
      if (this.id() !== id) return;
      // The server lists comments oldest first (x-baton-sort); the console keeps its order.
      this.comments.set(page.items);
      this.commentsFailed.set(null);
    } catch (error) {
      if (this.id() === id) this.commentsFailed.set(toApiError(error));
    }
  }

  private async loadChangelog(id: string): Promise<void> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/items/{itemId}/changelog', {path: {itemId: id}, query: {limit: 200}}));
      if (this.id() === id) this.changelog.set(page.items);
    } catch {
      if (this.id() === id) this.changelog.set([]);
    }
  }

  private async loadCandidates(): Promise<void> {
    const [members, teams] = await Promise.all([
      firstValueFrom(this.api.get('/v1/members', {query: {status: 'active', limit: 500}})).catch(() => null),
      firstValueFrom(this.api.get('/v1/teams', {query: {limit: 200}})).catch(() => null),
    ]);
    const people: MentionCandidate[] = (members?.items ?? [])
      .filter((member) => member.kind === 'person')
      .map((member) => ({name: member.display_name, kind: 'member' as const, detail: member.id === this.readerId() ? 'You' : 'Member'}));
    const groups: MentionCandidate[] = (teams?.items ?? []).filter((team) => !team.archived).map((team) => ({name: team.name, kind: 'team' as const, detail: 'Team'}));
    this.candidates.set([...people, ...groups].sort((a, b) => a.name.localeCompare(b.name)));
  }

  /** Copies `baton task edit <id>`: the console does not edit items; the CLI or an agent does. */
  protected async copyEditCommand(): Promise<void> {
    const command = this.editCommand();
    try {
      await navigator.clipboard.writeText(command);
      this.toasts.show(`Copied ${command}. Run it, or ask your agent to change the item.`);
    } catch {
      this.toasts.show(`To change this item, run ${command}, or ask your agent.`);
    }
  }

  /** "Lea Park · Claude Cowork", "Payments team", or "Nobody yet": who does the item, the person first. */
  protected readonly responsible = computed(() => {
    const assignee = this.item()?.assignee;
    if (assignee?.member && assignee.agent) return `${assignee.member.display_name} · ${assignee.agent.label ?? 'an agent'}`;
    if (assignee?.member) return assignee.member.display_name;
    if (assignee?.team) return `${assignee.team.name} team`;
    return 'Nobody yet';
  });

  /** "Ben Okafor", "Raj Mehta and the Payments team", or "Nobody": the consulted or the informed. */
  protected roleNames(holders: WorkItem['consulted']): string {
    const names = (holders ?? []).map((one) => (one.member && one.agent ? `${one.member.display_name} · ${one.agent.label ?? 'an agent'}` : (one.member?.display_name ?? (one.team ? `the ${one.team.name} team` : 'someone'))));
    return names.length ? listOf(names) : 'Nobody';
  }

  /** "In progress", "Done": an item state as its chip reads. */
  protected stateWord(state: WorkItem['state']): string {
    const chip = chipFor('item', state);
    const group = STATES.items as Record<string, {label: string}>;
    return chip ? (group[chip.state]?.label ?? state).toLowerCase() : state;
  }

  protected sessionWords(session: Session): string {
    return `${session.member?.display_name ?? 'a former member'} · ${agentOnDevice(session.agent, session.device)}`;
  }

  /** Each session's activity, newest first, with the results it recorded after it; then results without one. */
  protected readonly workRows = computed<readonly WorkRow[]>(() => {
    const loaded = this.loaded();
    if (!loaded) return [];
    const byActivity = this.resultsByActivity();
    const rows: WorkRow[] = [];
    const activities = [...loaded.activities].sort((a, b) => b.started_at.localeCompare(a.started_at) || a.id.localeCompare(b.id));
    for (const activity of activities) {
      rows.push({key: activity.id, activity});
      for (const result of byActivity.get(activity.id) ?? []) rows.push({key: result.id, result});
    }
    for (const result of byActivity.get(null) ?? []) rows.push({key: result.id, result});
    return rows;
  });

  protected own(comment: Comment): boolean {
    return comment.text.author?.id === this.readerId();
  }

  protected async post(text: string): Promise<void> {
    this.posting.set(true);
    this.postError.set(null);
    try {
      await firstValueFrom(this.api.post('/v1/items/{itemId}/comments', {path: {itemId: this.id()}, body: {text}, idempotencyKey: this.postKey}));
      this.postKey = newIdempotencyKey();
      this.composer()?.clear();
      this.announcer.announce('Comment posted.');
      await this.loadComments(this.id());
    } catch (error) {
      const why = this.problemText(toApiError(error));
      this.postError.set(said(`Your comment was not posted: ${why.text} Your text is kept below.`, why.failure));
    } finally {
      this.posting.set(false);
    }
  }

  protected startEdit(comment: Comment): void {
    this.editing.set(comment.id);
    this.editError.set(null);
    afterNextRender(
      () => {
        this.editor()?.setDraft(comment.text.text);
        this.editor()?.focus();
      },
      {injector: this.injector},
    );
  }

  protected async saveEdit(comment: Comment, text: string): Promise<void> {
    this.posting.set(true);
    this.editError.set(null);
    try {
      await firstValueFrom(this.api.patch('/v1/comments/{commentId}', {path: {commentId: comment.id}, body: {text, base_version: comment.version}, idempotencyKey: newIdempotencyKey()}));
      this.editing.set(null);
      this.announcer.announce('Comment saved.');
      await this.loadComments(this.id());
    } catch (error) {
      const failure = toApiError(error);
      const why = this.problemText(failure);
      this.editError.set(
        failure.problem && problemSlug(failure.problem) === 'stale-version'
          ? 'This comment changed while you were editing it. Your text is kept; reload the comments to see the current version.'
          : said(`Your change was not saved: ${why.text} Your text is kept.`, why.failure),
      );
    } finally {
      this.posting.set(false);
    }
  }

  protected askDelete(comment: Comment): void {
    this.deleting.set(comment);
    this.deleteError.set(null);
    afterNextRender(() => this.deleteDialog()?.open(), {injector: this.injector});
  }

  protected async confirmDelete(): Promise<void> {
    const comment = this.deleting();
    if (!comment) return;
    this.posting.set(true);
    try {
      await firstValueFrom(this.api.delete('/v1/comments/{commentId}', {path: {commentId: comment.id}, idempotencyKey: newIdempotencyKey()}));
      this.deleteDialog()?.close();
      this.deleting.set(null);
      this.toasts.show('Comment deleted. The journal keeps that it was deleted.');
      await this.loadComments(this.id());
    } catch (error) {
      const why = this.problemText(toApiError(error));
      this.deleteError.set(said(`Your comment was not deleted: ${why.text}`, why.failure));
    } finally {
      this.posting.set(false);
    }
  }

  protected async toggleWatch(): Promise<void> {
    const item = this.item();
    const loaded = this.loaded();
    if (!item || !loaded) return;
    this.watchBusy.set(true);
    this.watchError.set(null);
    try {
      if (item.watching) await firstValueFrom(this.api.delete('/v1/items/{itemId}/watchers/me', {path: {itemId: item.id}, idempotencyKey: newIdempotencyKey()}));
      else await firstValueFrom(this.api.put('/v1/items/{itemId}/watchers/me', {path: {itemId: item.id}, idempotencyKey: newIdempotencyKey()}));
      this.loaded.set({...loaded, item: {...item, watching: !item.watching}});
      this.toasts.show(item.watching ? `You no longer watch ${item.title}.` : `You watch ${item.title} now. Its changes come to your inbox.`);
    } catch (error) {
      this.watchError.set(this.problemText(toApiError(error)));
    } finally {
      this.watchBusy.set(false);
    }
  }

  /** The sentence for a failed action, with the failure behind it for Copy details. */
  private problemText(failure: ApiError): Said {
    if (failure.unreachable) return said('baton did not answer. Try again in a moment.');
    return saidFor(failure, 'baton could not do this. Try again in a moment.', {project: this.projectName(), now: this.clock.now(), zone: this.zone});
  }

  protected countOf(amount: number | undefined | null, word: string): string {
    return count(amount ?? 0, word);
  }

  /** A result as people name it ("DE fees", "EU fee report.docx"), as the Run view names it. */
  protected resultName(result: Result): string {
    return resultTitle(result);
  }

  protected resultLabel(result: Result): string {
    const kinds: Record<Result['kind'], string> = {
      commit: 'Commit',
      pull_request: 'Pull request',
      ci_run: 'CI run',
      release_tag: 'Release',
      deployment: 'Deployment',
      document_version: 'Document version',
      file: 'File',
      test_report: 'Test report',
      dataset_version: 'Dataset version',
      analysis: 'Analysis',
      finding: 'Finding',
      decision: 'Decision',
      report: 'Report',
      deck: 'Deck',
    };
    return kinds[result.kind];
  }

  protected checksLine(result: Result): string {
    const checks = result.checks ?? [];
    const passed = checks.filter((check) => check.outcome === 'passed').length;
    const parts: string[] = [];
    if (checks.length) parts.push(passed === checks.length ? `${count(checks.length, 'check')} passed` : `${passed} of ${count(checks.length, 'check')} passed`);
    const approval = (result.approvals ?? []).find((one) => one.verdict === 'approved');
    if (result.self_approved_single_member) parts.push('self-approved (one-member organization)');
    else if (approval?.approver.member) parts.push(`approved by ${approval.approver.member.display_name}`);
    return parts.join(' · ');
  }
}
