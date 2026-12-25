import {Component, DestroyRef, ElementRef, ViewEncapsulation, afterNextRender, computed, effect, inject, input, signal, untracked, Injector} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {Subscription, debounceTime, firstValueFrom, merge} from 'rxjs';
import {
  CopyDetails,
  AgentMark,
  Avatar,
  Banner,
  Card,
  ClaimPill,
  Command,
  Icon,
  LiveAnnouncer,
  PageHeader,
  Rows,
  SessionMark,
  Skeleton,
  Tip,
  Clock,
  READER_TIME_ZONE,
  absoluteTime,
  agentName,
  claimInSentence,
  claimPattern,
  clockWithSeconds,
  count,
  ordinal,
  problemSlug,
  serviceAccountFor,
  type Claim,
  type Handoff,
  type IconName,
  type InboxItem,
  type PersonStatus,
  type Presence,
  type Agent,
  type Session,
  type Trail,
  type WhoReport,
} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {TimeControl} from '../../core/time-control';
import {Projects, projectTile} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {SheetRoute} from '../../core/sheet-route';
import {ClaimSheet} from '../../claims/claim-sheet';
import {SessionSheet} from '../../sessions/session-sheet';
import {TimeControlButton} from '../../ui/time-control';
import {historyLink, inUseLink, liveLink, projectLink} from '../../core/routes';
import {LiveTabs} from './live-tabs';
import {receiverName} from '../../sessions/end-words';
import {runStepFacts, type StepFacts} from '../../sessions/sub-agents';
import {NewProjectDialog} from '../../ui/new-project/new-project-dialog';
import {ProjectUnavailable} from '../../ui/project-unavailable';

import {
  subAgentLines,
  Blockers,
  AcrossRow,
  ReaderConflict,
  SessionRow,
  boardChange,
  acrossContext,
  acrossRows,
  agentCount,
  boardContext,
  changeSummary,
  claimOrder,
  doingLink,
  endedLine,
  groupByPerson,
  lastSeen,
  liveRows,
  readerHasAgent,
  rowName,
  readerWait,
  personMeta,
  sessionDoing,
  sessionPlace,
  sharedHolders,
} from './live-model';

/** A card of the board's people (or devices): who, their status, and one row per live session. */
interface BoardGroup {
  readonly key: string;
  readonly name: string;
  readonly meta: string | null;
  readonly memberId: string | null;
  readonly isReader: boolean;
  readonly status: PersonStatus | null;
  readonly device: boolean;
  readonly icon: IconName;
  readonly rows: readonly SessionRow[];
  readonly parked: readonly Claim[];
}

const STATUS_ORDER: PersonStatus[] = ['active', 'idle', 'stale'];

const RETRY_MS = 10_000;
const SLOW_MS = 10_000;
interface Team {
  readonly id: string;
  readonly name: string;
  readonly members: readonly {readonly id: string; readonly lead: boolean}[];
}

/**
 * Live, People (console.md, Live): who and which agents work on what right now, and whether anything is in someone's
 * way. People with their sessions and amber batons, a wait on the row it concerns (the Inbox answers it, D250),
 * filters in the URL, sheets for sessions and claims, and calm live updates. With no project in the address it is
 * Live in All projects: one row per project with who works now and the first wait (D261).
 */
@Component({
  selector: 'bt-live-page',
  imports: [CopyDetails, AgentMark, Avatar, Banner, Card, ClaimPill, ClaimSheet, Command, Icon, LiveTabs, NewProjectDialog, PageHeader, ProjectUnavailable, RouterLink, Rows, SessionMark, SessionSheet, Skeleton, Tip, TimeControlButton],
  templateUrl: './live.html',
  // The session rows are global classes of the design system, loaded with the board that uses them.
  styleUrls: ['./live.css', '../../../../../baton-ui/src/styles/screens/sessions.css'],
  encapsulation: ViewEncapsulation.None,
})
export class LivePage {
  /** The project in the address (route parameters); none in All projects. */
  readonly org = input<string | undefined>(undefined);
  readonly project = input<string | undefined>(undefined);
  /** Query parameters (router input binding). */
  readonly group = input<string | undefined>(undefined);
  readonly team = input<string | undefined>(undefined);
  readonly person = input<string | undefined>(undefined);
  readonly session = input<string | undefined>(undefined);
  readonly claim = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  protected readonly reader = inject(ConsoleSession);
  protected readonly projects = inject(Projects);
  protected readonly live = inject(LiveStream);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly router = inject(Router);
  private readonly sheets = inject(SheetRoute);
  private readonly host: ElementRef<HTMLElement> = inject(ElementRef);
  private readonly injector = inject(Injector);
  private readonly clock = inject(Clock);
  protected readonly time = inject(TimeControl);
  private readonly zone = inject(READER_TIME_ZONE);

  protected readonly report = signal<WhoReport | null>(null);
  protected readonly presence = signal<Presence | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly presenceFailed = signal<ApiError | null>(null);
  protected readonly loading = signal(true);
  protected readonly slow = signal(false);
  protected readonly blockers = signal<Blockers>(new Map());
  /** The inbox item that answers each wait on the reader's claims: `resource key|waiter's member id` → item id. */
  private readonly waitItems = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly needsLoaded = signal(false);
  /** The reader's agents (listAgents); null until read, so the no-agent banner never flashes. */
  private readonly readerAgents = signal<readonly Agent[] | null>(null);
  /** No agent acts for the reader yet: Live offers Connect in your chats above the people (R46.9). */
  protected readonly noAgent = computed(() => {
    const agents = this.readerAgents();
    const report = this.report();
    if (!agents || !report) return false;
    return !readerHasAgent(this.readerId(), {sessions: report.sessions.map((row) => row.session), agents});
  });
  /** The people's capabilities, for their card's meta line ("Payments team, data analysis"). */
  private readonly capabilities = signal<ReadonlyMap<string, readonly string[]>>(new Map());
  protected readonly readerConflict = signal<ReaderConflict | null>(null);
  /** The answer names the reader's conflict only when it is in the project the board shows (or on All projects). */
  private readonly conflictInScope = computed(() => {
    const conflict = this.readerConflict();
    const scope = this.scopeProject();
    return conflict && (!scope || !conflict.project || conflict.project === scope.id) ? conflict : null;
  });
  protected readonly parked = signal<readonly Claim[]>([]);
  protected readonly handoffs = signal<ReadonlyMap<string, Handoff>>(new Map());
  /** The running steps the sub-agents on the board run that their rows do not name, read from their runs. */
  private readonly laneSteps = signal<ReadonlyMap<string, StepFacts>>(new Map());
  /** Where the session sheet puts the focus when a sub-agent's line opened it: that sub-agent, or Sub-agents. */
  protected readonly sheetFocus = signal<string | null>(null);
  protected readonly teams = signal<readonly Team[]>([]);
  protected readonly filtersOpen = signal(false);
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private generation = 0;

  protected readonly byDevice = computed(() => this.group() === 'device');
  /** The project's key from the address; null in All projects, the place that lists every project (D261). */
  protected readonly projectKey = computed(() => (this.org() && this.project() ? `${this.org()}/${this.project()}` : null));
  protected readonly allProjects = computed(() => !this.projectKey());
  /** The project Live shows: the one in the address, which the place block shows too. */
  protected readonly scopeProject = computed(() => {
    const key = this.projectKey();
    return key ? (this.projects.byKey(key) ?? null) : null;
  });
  /** An address naming no project the reader can see, or a project list that did not load: Live reads nothing. */
  protected readonly unavailable = computed(() => {
    const kind = this.projects.scopeOf(this.projectKey()).kind;
    return kind === 'missing' || kind === 'failed' ? kind : null;
  });
  private readonly readable = computed(() => {
    const kind = this.projects.scopeOf(this.projectKey()).kind;
    return kind === 'all' || kind === 'project';
  });
  protected readonly scopeName = computed(() => {
    const key = this.projectKey();
    return key ? (this.projects.knownName(key) ?? 'this project') : (this.reader.me()?.organization.name ?? 'your projects');
  });
  protected readonly trail = computed<Trail>(() => {
    const key = this.projectKey();
    return key ? [this.projects.trailStep(key)] : [{label: 'All projects', icon: 'layers'}];
  });
  protected readonly readerId = computed(() => this.reader.me()?.member.id ?? null);
  protected readonly filtered = computed(() => !!this.team() || !!this.person());

  protected readonly rows = computed<SessionRow[]>(() => {
    const report = this.report();
    if (!report) return [];
    const person = this.person();
    const target = person === 'me' ? this.readerId() : person;
    return liveRows(report).filter((row) => !target || row.session.member?.id === target);
  });
  protected readonly people = computed(() =>
    groupByPerson(
      this.rows(),
      this.readerId(),
      (memberId) => this.teamOf(memberId),
      this.filtered() ? [] : this.parked(),
      this.scopeName(),
      this.conflictInScope() && this.readerId() ? new Set([this.readerId()!]) : new Set(),
    ),
  );
  protected readonly handoffOf = (claim: Claim) => {
    const handoff = claim.carried_by ? this.handoffs().get(claim.carried_by) : undefined;
    return handoff ? {to: receiverName(handoff, this.readerId()), until: handoff.expires_at.at} : null;
  };
  protected readonly holders = computed(() => sharedHolders(this.rows()));
  protected readonly holdersOf = (claim: Claim) => this.holders().get(claim.resource_key);
  protected readonly context = computed(() => {
    if (this.unavailable() === 'missing') return `No project ${this.projectKey()} that you can see`;
    if (this.unavailable() === 'failed') return 'baton could not load your projects';
    if (this.loading() && !this.report()) {
      if (this.allProjects()) return 'Loading who works across your projects…';
      const name = this.projects.knownName(this.projectKey()!);
      return name ? `Loading who works in ${name}…` : 'Loading who works here…';
    }
    if (this.denied()) return `${this.projects.knownName(this.projectKey() ?? '') ?? 'This project'} is visible to its team only`;
    if (this.failure() && !this.report()) return 'Live could not load';
    if (this.newOrganization()) return 'Nothing to show yet';
    if (this.live.state() === 'reconnecting' && this.lastHeard()) return `Showing what baton knew at ${this.lastHeard()}. Reconnecting…`;
    if (this.allProjects() && !this.filtered()) return acrossContext(this.across(), this.firstWait());
    return boardContext({rows: this.rows(), people: this.people(), scope: this.scopeName(), filtered: this.filtered(), past: this.time.moment(), wait: this.firstWait()});
  });
  /** The first wait on a claim the reader holds: "Ben waits for 3 Fees by country". */
  protected readonly firstWait = computed(() => {
    const reader = this.readerId();
    if (!reader || this.time.active()) return null;
    return readerWait(this.rows().flatMap((row) => row.claims), reader);
  });
  /** All projects: one row per project the reader can see, where someone waits first, then by name. */
  protected readonly across = computed<AcrossRow[]>(() => acrossRows(this.projects.all(), this.rows(), this.readerId()));
  /** The things in use the In use tab counts: one per claimed resource, whatever its number of holders. */
  protected readonly inUseCount = computed(() => {
    const report = this.report();
    if (!report) return null;
    return new Set(report.sessions.flatMap((row) => row.claims).filter((claim) => claim.state === 'granted').map((claim) => claim.resource_key)).size;
  });
  protected readonly lastHeard = computed(() => {
    const heard = this.live.lastHeard();
    return heard ? clockWithSeconds(heard, this.zone) : null;
  });
  protected readonly filterCount = computed(() => this.filterChips().length);
  protected readonly filterLabel = computed(() => (this.filterCount() ? `Filter, ${this.filterCount()} on` : 'Filter'));
  protected readonly filterWords = computed(() => this.filterChips().map((chip) => chip.label).join(' and '));
  /** People (or devices) as the cards of the board, each with its live sessions. */
  protected readonly groups = computed<BoardGroup[]>(() => {
    if (this.byDevice()) {
      // Each device or chat app with its agents counted, never its sessions (console.md, Live).
      return this.devices().map((device) => ({
        key: device.entry.device.id ?? device.entry.device.name,
        name: device.entry.device.kind === 'connector' && device.entry.member ? `${device.entry.member.display_name}’s chats` : device.entry.device.name,
        meta: [[device.entry.device.kind === 'connector' ? null : device.entry.member?.display_name, device.entry.device.kind === 'connector' ? null : device.entry.device.platform].filter(Boolean).join(', '), count(agentCount(device.rows), 'agent')].filter(Boolean).join(': ') || null,
        memberId: device.entry.member?.id ?? null,
        isReader: false,
        status: null,
        device: true,
        icon: device.entry.device.kind === 'cloud' ? 'cloud' : device.entry.device.kind === 'connector' ? 'plug' : 'laptop',
        rows: device.rows,
        parked: [],
      }));
    }
    return this.people().map((person) => {
      const memberId = person.rows[0]?.session.member?.id ?? (person.parked[0]?.holder.member?.id ?? null);
      const states = person.rows.map((row) => row.session.state);
      const status = STATUS_ORDER.find((state) => states.includes(state)) ?? null;
      return {
        key: person.key,
        name: person.name,
        meta: personMeta(this.teamFor(memberId), memberId ? this.capabilities().get(memberId) : undefined),
        memberId,
        isReader: person.isReader,
        status,
        device: false,
        icon: 'user' as IconName,
        rows: person.rows,
        parked: person.parked,
      };
    });
  });
  protected readonly denied = computed(() => this.failure()?.status === 403);
  /** A past moment the server refused: in the future, or older than the history baton keeps. */
  protected readonly momentProblem = computed(() => {
    const problem = this.failure()?.problem;
    if (!problem || !this.time.active()) return null;
    const slug = problemSlug(problem);
    if (slug === 'as-of-in-future') return 'That moment is still to come. Pick a moment in the past, or go back to now.';
    if (slug === 'as-of-before-retention') {
      const oldest = (problem as {oldest_as_of?: string}).oldest_as_of;
      return oldest
        ? `baton keeps history back to ${absoluteTime(new Date(oldest), this.clock.now(), this.zone)}. Pick a later moment.`
        : 'baton no longer keeps the history of that moment. Pick a later moment.';
    }
    return null;
  });
  protected readonly newOrganization = computed(() => this.projects.loaded() && this.projects.all().length === 0);
  /** Admins and a team's leads make projects (R58.1, D186). */
  protected readonly mayCreateProject = computed(() => this.reader.isAdmin() || this.teams().some((team) => team.members.some((one) => one.id === this.readerId() && one.lead)));
  protected readonly filterChips = computed(() => {
    const chips: {label: string; param: string; value?: string | null}[] = [];
    const team = this.team();
    if (team) chips.push({label: `Team: ${this.teams().find((t) => t.id === team)?.name ?? 'a team'}`, param: 'team'});
    const person = this.person();
    if (person) {
      const name = person === 'me' ? 'only me' : this.report()?.sessions.find((row) => row.session.member?.id === person)?.session.member?.display_name ?? 'a person';
      chips.push({label: `Person: ${name}`, param: 'person'});
    }
    return chips;
  });
  protected readonly people$ = computed(() => {
    const seen = new Map<string, string>();
    for (const row of this.report()?.sessions ?? []) if (row.session.member) seen.set(row.session.member.id, row.session.member.display_name);
    return [...seen.entries()].map(([id, name]) => ({id, name})).sort((a, b) => a.name.localeCompare(b.name));
  });
  protected readonly devices = computed(() => {
    const presence = this.presence();
    if (!presence) return [];
    const byId = new Map(this.rows().map((row) => [row.session.id, row]));
    return presence.devices
      .map((entry) => ({
        entry,
        rows: entry.sessions.filter((session) => session.state !== 'ended').map((session) => byId.get(session.id) ?? {session, step: null, claims: []}),
      }))
      .filter((device) => device.rows.length || device.entry.locks.length)
      .sort((a, b) => (a.entry.member?.display_name ?? '').localeCompare(b.entry.member?.display_name ?? '') || a.entry.device.name.localeCompare(b.entry.device.name));
  });
  protected readonly projectMapLink = computed(() => {
    const key = this.projectKey();
    return key ? inUseLink(key) : null;
  });
  protected readonly liveOf = (key: string) => liveLink(key);
  protected readonly tileOf = projectTile;
  protected readonly historyOf = computed(() => historyLink(this.projectKey()));
  protected readonly sourcesLink = computed(() => {
    const key = this.projectKey();
    return key ? projectLink(key, 'settings', 'sources') : null;
  });

  constructor() {
    const destroy = inject(DestroyRef);
    effect(() => {
      // Reload when the scope changes: the project, the team, the grouping or the moment shown.
      this.scopeProject();
      this.team();
      this.byDevice();
      this.time.param();
      if (this.unavailable()) untracked(() => this.loading.set(false));
      if (!this.readable()) return;
      untracked(() => void this.load());
    });
    const subscriptions: Subscription[] = [
      this.live
        .on('claim.', 'session.', 'presence.digest', 'handoff.', 'status.', 'activity.', 'run.', 'step.', 'lane.')
        .pipe(debounceTime(300))
        .subscribe(() => {
          void this.load(true);
          void this.loadWaits();
        }),
      merge(this.live.on('inbox.', 'handoff.', 'decision.'))
        .pipe(debounceTime(300))
        .subscribe(() => void this.loadWaits()),
      this.live.reloads.subscribe(() => void this.load(true).then(() => this.live.caughtUp())),
    ];
    void this.loadWaits();
    void this.loadAgents();
    void this.loadTeams();
    void this.loadCapabilities();
    destroy.onDestroy(() => {
      subscriptions.forEach((subscription) => subscription.unsubscribe());
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  /** "Payments", or "Payments lead" for its lead: the person's first team (teams in name order). */
  protected teamOf(memberId: string | null): string | null {
    const team = this.teamFor(memberId);
    return team ? (team.lead ? `${team.name} lead` : team.name) : null;
  }

  private teamFor(memberId: string | null): {name: string; lead: boolean} | null {
    if (!memberId) return null;
    const team = this.teams().find((one) => one.members.some((member) => member.id === memberId));
    if (!team) return null;
    return {name: team.name, lead: !!team.members.find((member) => member.id === memberId)?.lead};
  }

  protected personOf(session: Session): string {
    return session.member?.display_name ?? session.on_behalf_of?.display_name ?? 'A service account';
  }

  /** The row's agent and where it runs, or for a direct session its person and where she works (D726). */
  protected readonly rowName = rowName;

  /**
   * The wait on a row (console.md, Live): a session waiting for a part someone holds says so after its pills, in the
   * violet of waits on a person. When the reader holds the part, it links to the Inbox item that answers it.
   */
  protected waitNote(row: SessionRow): {readonly text: string; readonly link: readonly string[] | null} | null {
    const waiting = row.claims.find((claim) => claim.state === 'waiting');
    if (!waiting) return null;
    const held = this.rows()
      .flatMap((one) => one.claims)
      .find((claim) => claim.state === 'granted' && claim.resource_key === waiting.resource_key);
    const since = waiting.requested_at ? ` since ${absoluteTime(new Date(waiting.requested_at), this.clock.now(), this.zone)}` : '';
    if (held && held.holder.member?.id === this.readerId()) {
      const line = waiting.queue_position && waiting.queue_position > 1 ? `${ordinal(waiting.queue_position)} in line` : 'first in line';
      const item = this.waitItems().get(`${waiting.resource_key}|${waiting.holder.member?.id ?? ''}`);
      return {text: `Waits for you, ${line}${since}`, link: item && !this.time.active() ? ['/inbox', item] : null};
    }
    const holder = held?.holder.member?.display_name;
    return {text: holder ? `Waits for ${holder}${since}` : `Waits${since}`, link: null};
  }

  protected readonly ordered = claimOrder;

  protected place(session: Session) {
    return sessionPlace(session, this.scopeProject()?.key ?? null);
  }

  protected readonly doingLink = doingLink;
  protected readonly serviceAccountFor = serviceAccountFor;

  protected doing(row: SessionRow) {
    return sessionDoing(row, this.clock.now(), (at) => absoluteTime(at, this.clock.now(), this.zone), this.time.moment());
  }

  protected seen(session: Session): string {
    return this.time.active() ? absoluteTime(new Date(session.last_seen_at), this.clock.now(), this.zone) : lastSeen(session, this.clock.now(), (at) => absoluteTime(at, this.clock.now(), this.zone));
  }

  /** Who waits for a claim the board can name: "Ben Okafor, 1st, since 10:31". */
  protected waitingWords(claim: Claim): string | null {
    if (claim.state !== 'granted' || !claim.queue_length) return null;
    const waiter = this.rows()
      .flatMap((row) => row.claims)
      .filter((other) => other.state === 'waiting' && other.resource_key === claim.resource_key)
      .sort((a, b) => (a.queue_position ?? 99) - (b.queue_position ?? 99))[0];
    if (!waiter) return null;
    const since = waiter.requested_at ? `, since ${absoluteTime(new Date(waiter.requested_at), this.clock.now(), this.zone)}` : '';
    return `${waiter.holder.member?.display_name ?? 'Someone'}, ${ordinal(waiter.queue_position ?? 1)}${since}`;
  }

  protected onlyPerson(memberId: string, menu: string): void {
    document.getElementById(menu)?.hidePopover();
    this.setParam('person', memberId);
  }

  private async load(live = false): Promise<void> {
    // Never a read without the project the address names: it would answer for the whole organization.
    if (!this.readable()) return;
    const generation = ++this.generation;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (!live) {
      this.loading.set(true);
      this.slow.set(false);
    }
    const slowTimer = setTimeout(() => this.slow.set(true), SLOW_MS);
    const project = this.scopeProject();
    const asOf = this.time.param();
    const query = {project: project?.id, team: this.team(), as_of: asOf};
    const before = this.rows();
    const focused = this.focusedSession();
    try {
      const [answer, presence] = await Promise.all([
        firstValueFrom(this.api.getWithHeaders('/v1/reports/who', {query})),
        this.byDevice()
          ? firstValueFrom(this.api.get('/v1/presence', {query: {project: project?.id, as_of: asOf}})).catch((error: unknown) => {
              this.presenceFailed.set(toApiError(error));
              return null;
            })
          : Promise.resolve(null),
      ]);
      const report = answer.body as WhoReport;
      this.time.answeredWith(answer.asOf, answer.position);
      const [parked, handoffs] = await Promise.all([this.loadParked(project?.id), this.loadHandoffs(report)]);
      if (generation !== this.generation) return;
      if (presence) this.presenceFailed.set(null);
      this.parked.set(parked);
      this.handoffs.set(handoffs);
      this.report.set(report);
      this.presence.set(presence);
      this.failure.set(null);
      await this.loadBlockers(report, generation);
      void this.loadLaneSteps(report, generation);
      if (live) this.announceChanges(before, focused);
    } catch (error) {
      if (generation !== this.generation) return;
      const failure = toApiError(error);
      this.failure.set(failure);
      if (failure.status !== 403 && failure.status !== 404) this.retryTimer = setTimeout(() => void this.load(), RETRY_MS);
    } finally {
      clearTimeout(slowTimer);
      if (generation === this.generation) {
        this.loading.set(false);
        this.slow.set(false);
      }
    }
  }

  /**
   * The steps of the sub-agents a row does not name itself: one read of each run a session runs or owns, only when one
   * of its live lanes runs a step the row does not name. A run the reader may not see names no step.
   */
  private async loadLaneSteps(report: WhoReport, generation: number): Promise<void> {
    const runs = new Set<string>();
    for (const row of report.sessions) {
      const named = row.run_step?.id;
      const unnamed = (row.session.lanes ?? []).some((lane) => !lane.ended_at && lane.step && lane.step !== named);
      if (!unnamed) continue;
      for (const run of [row.run_step?.run.id, row.session.run?.id]) if (run) runs.add(run);
    }
    const steps = new Map<string, StepFacts>();
    const projectId = this.scopeProject()?.id ?? null;
    await Promise.all(
      [...runs].map(async (runId) => {
        try {
          const run = await firstValueFrom(this.api.get('/v1/runs/{runId}', {path: {runId}, query: {as_of: this.time.param()}}));
          for (const [id, facts] of runStepFacts(run, projectId)) steps.set(id, facts);
        } catch {
          // The line then reads "No step named", as for a run the reader may not see.
        }
      }),
    );
    if (generation === this.generation) this.laneSteps.set(steps);
  }

  protected subAgents(row: SessionRow) {
    return subAgentLines(row, this.laneSteps(), (at) => absoluteTime(at, this.clock.now(), this.zone));
  }

  /** A sub-agent's line opens its session's sheet on that sub-agent; "and 2 more sub-agents" on Sub-agents. */
  protected openSubAgent(session: Session, focus: string): void {
    this.sheetFocus.set(focus);
    this.sheets.open('session', session.id, ['claim']);
  }

  /** Claims parked for a member's next coding session (they have no session, so the who report omits them). */
  private async loadParked(projectId: string | undefined): Promise<readonly Claim[]> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/claims', {query: {project: projectId, live: true, limit: 200, as_of: this.time.param()}}));
      return page.items.filter((claim) => claim.lease_class === 'parked');
    } catch {
      return [];
    }
  }

  /** The pending handoffs that carry claims on the board, so their batons follow the handoff. */
  private async loadHandoffs(report: WhoReport): Promise<ReadonlyMap<string, Handoff>> {
    const ids = [...new Set(report.sessions.flatMap((row) => row.claims).map((claim) => claim.carried_by).filter((id): id is string => !!id))];
    const found = new Map<string, Handoff>();
    await Promise.all(
      ids.map(async (handoffId) => {
        try {
          const handoff = await firstValueFrom(this.api.get('/v1/handoffs/{handoffId}', {path: {handoffId}}));
          if (handoff.state === 'proposed' || handoff.state === 'acknowledged') found.set(handoffId, handoff);
        } catch {
          // A handoff the reader cannot read: its claims show their lease instead.
        }
      }),
    );
    return found;
  }

  /** For each waiting claim, the granted claims it waits behind, as the server's overlap filter finds them. */
  private async loadBlockers(report: WhoReport, generation: number): Promise<void> {
    const waiting = report.sessions.flatMap((row) => row.claims).filter((claim) => claim.state === 'waiting' && claim.resource.kind === 'path');
    const found = new Map<string, readonly Claim[]>();
    await Promise.all(
      waiting.map(async (claim) => {
        const pattern = claim.resource.patterns?.[0];
        if (!pattern) return;
        try {
          const page = await firstValueFrom(this.api.get('/v1/claims', {query: {overlaps: pattern, state: 'granted', project: claim.project ?? undefined, limit: 20}}));
          found.set(claim.id, page.items.filter((other) => other.holder.session?.id !== claim.holder.session?.id));
        } catch {
          found.set(claim.id, []);
        }
      }),
    );
    if (generation === this.generation) this.blockers.set(found);
  }

  /** What acts for the reader besides their sessions: their devices and connectors. */
  private async loadAgents(): Promise<void> {
    try {
      const me = this.readerId() ?? (await this.reader.load())?.member.id;
      if (!me) return;
      this.readerAgents.set((await firstValueFrom(this.api.get('/v1/agents', {query: {member: me, limit: 50}}))).items);
    } catch {
      // Unknown is not "none": without the answer the board shows no banner.
      this.readerAgents.set(null);
    }
  }

  /**
   * From the reader's inbox: their own conflict (for the context line) and the item that answers each wait on a
   * part they hold (for the row's Answer in your inbox). Live lists nothing else of the inbox (D250).
   */
  private async loadWaits(): Promise<void> {
    let items: readonly InboxItem[];
    try {
      items = (await firstValueFrom(this.api.get('/v1/inbox', {query: {done: false, limit: 50}}))).items;
    } catch {
      this.needsLoaded.set(true);
      return;
    }
    const resolved = await Promise.all(
      items.map(async (item): Promise<{conflict?: ReaderConflict; waitKey?: string} | null> => {
        try {
          if (item.kind === 'contention') {
            const conflict = await this.conflictOf(item);
            return conflict ? {conflict: conflict.words} : null;
          }
          if (item.kind !== 'request') return null;
          const request = await firstValueFrom(this.api.get('/v1/requests/{requestId}', {path: {requestId: item.ref}}));
          if (request.state !== 'open' || request.kind !== 'handoff') return null;
          const subject = request.subject ?? '';
          const claimId = subject.startsWith('claim:') ? subject.slice('claim:'.length) : null;
          const held = claimId ? await firstValueFrom(this.api.get('/v1/claims/{claimId}', {path: {claimId}})).catch(() => null) : null;
          return held ? {waitKey: `${held.resource_key}|${request.from.member?.id ?? ''}`} : null;
        } catch {
          return null;
        }
      }),
    );
    const waits = new Map<string, string>();
    resolved.forEach((entry, index) => {
      if (entry?.waitKey && !waits.has(entry.waitKey)) waits.set(entry.waitKey, items[index].id);
    });
    this.waitItems.set(waits);
    this.readerConflict.set(resolved.find((entry) => entry?.conflict)?.conflict ?? null);
    this.needsLoaded.set(true);
  }

  /** The reader's conflict behind a contention notice: what their session asked for and who holds it. */
  private async conflictOf(item: InboxItem): Promise<{words: ReaderConflict; blocker: string | null; claims: readonly Claim[]} | null> {
    const claimId = item.ref.startsWith('claim:') ? item.ref.slice('claim:'.length) : item.ref;
    if (!claimId.startsWith('clm_')) return null;
    const asked = await firstValueFrom(this.api.get('/v1/claims/{claimId}', {path: {claimId}}));
    const pattern = asked.resource.patterns?.[0];
    if (!pattern) return null;
    const holders = (await firstValueFrom(this.api.get('/v1/claims', {query: {overlaps: pattern, state: 'granted', project: asked.project ?? undefined, limit: 20}}))).items.filter(
      (other) => other.holder.member?.id !== asked.holder.member?.id,
    );
    const blocker = holders[0];
    if (!blocker) return null;
    const words: ReaderConflict = {
      whose: `Your ${agentName(asked.holder.agent)} session on ${asked.holder.device?.name ?? 'a device'}`,
      asked: claimInSentence(asked),
      holder: blocker.holder.member?.display_name ?? 'someone',
      heldAs: claimInSentence(blocker),
      until: blocker.lease_end ? absoluteTime(new Date(blocker.lease_end.at), this.clock.now(), this.zone) : null,
      project: asked.project ?? null,
    };
    return {words, blocker: blocker.id, claims: [blocker]};
  }

  private async loadCapabilities(): Promise<void> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/members', {query: {limit: 200}}));
      this.capabilities.set(new Map(page.items.map((member) => [member.id, member.capabilities ?? []])));
    } catch {
      this.capabilities.set(new Map());
    }
  }

  private async loadTeams(): Promise<void> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/teams', {query: {limit: 200}}));
      this.teams.set(
        page.items
          .filter((team) => !team.archived)
          .map((team) => ({id: team.id, name: team.name, members: (team.members ?? []).map((one) => ({id: one.member.id, lead: one.role === 'lead'}))}))
          .sort((a, b) => a.name.localeCompare(b.name)),
      );
    } catch {
      this.teams.set([]);
    }
  }

  private focusedSession(): {id: string; index: number} | null {
    const active = document.activeElement?.closest<HTMLElement>('[data-session]');
    if (!active || !this.host.nativeElement.contains(active)) return null;
    const all = [...this.host.nativeElement.querySelectorAll<HTMLElement>('[data-session]')];
    return {id: active.dataset['session'] ?? '', index: all.indexOf(active)};
  }

  /** Speaks a summary of what changed, at most every 10 seconds; keeps focus when a focused row leaves. */
  private announceChanges(before: readonly SessionRow[], focused: {id: string; index: number} | null): void {
    const change = boardChange(before, this.rows());
    const summary = changeSummary(change);
    if (focused && !this.rows().some((row) => row.session.id === focused.id)) {
      const gone = before.find((row) => row.session.id === focused.id);
      afterNextRender(
        () => {
          const all = [...this.host.nativeElement.querySelectorAll<HTMLElement>('[data-session] button.session')];
          (all[focused.index] ?? all[focused.index - 1] ?? all[0])?.focus();
          this.announcer.announce(gone ? endedLine(gone.session) : 'The session ended.');
        },
        {injector: this.injector},
      );
      return;
    }
    if (summary) this.announcer.summarize(summary);
  }

  protected retry(): void {
    void this.load();
  }

  protected setParam(param: string, value: string | null): void {
    void this.router.navigate([], {queryParams: {[param]: value}, queryParamsHandling: 'merge'});
  }

  protected clearFilters(): void {
    void this.router.navigate([], {queryParams: {team: null, person: null}, queryParamsHandling: 'merge'});
  }

  protected openSession(session: Session): void {
    this.sheetFocus.set(null);
    this.sheets.open('session', session.id, ['claim']);
  }

  protected openClaim(claim: Claim): void {
    this.sheets.open('claim', claim.id, ['session']);
  }

  protected closeSheet(param: 'session' | 'claim'): void {
    this.sheets.close(param);
  }

  protected deviceHeading(entry: Presence['devices'][number], sessions: number): string {
    const owner = entry.member ? `, ${entry.member.display_name}’s` : '';
    const platform = entry.device.platform ? ` ${entry.device.platform}` : '';
    return `${entry.device.name}${owner}${platform}, ${count(sessions, 'session')}`;
  }

  protected readonly claimPattern = claimPattern;
}
