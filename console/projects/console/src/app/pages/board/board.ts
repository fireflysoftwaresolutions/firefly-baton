import {Component, DestroyRef, ElementRef, ViewEncapsulation, afterNextRender, computed, effect, inject, input, signal, untracked, Injector} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {Subscription, debounceTime, firstValueFrom, merge} from 'rxjs';
import {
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
  claimPattern,
  clockWithSeconds,
  count,
  firstName,
  inboxKind,
  ordinal,
  possessive,
  problemSlug,
  relativeTime,
  resourceWords,
  type Claim,
  type Handoff,
  type IconName,
  type InboxItem,
  type PersonStatus,
  type Presence,
  type Device,
  type Session,
  type WhoReport,
} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {TimeControl} from '../../core/time-control';
import {Preferences} from '../../core/preferences';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {SheetRoute} from '../../core/sheet-route';
import {ClaimSheet} from '../../claims/claim-sheet';
import {SessionSheet} from '../../sessions/session-sheet';
import {TimeControlButton} from '../../ui/time-control';
import {WAITING_KINDS} from '../../core/inbox-count';
import {receiverName} from '../../sessions/end-words';
import {NewProjectDialog} from '../../ui/new-project/new-project-dialog';

const withArticle = (noun: string) => (/^[aeiou]/.test(noun) ? `an ${noun}` : `a ${noun}`);
import {
  Blockers,
  NeedsInput,
  ReaderConflict,
  WaitingItem,
  SessionRow,
  boardChange,
  boardContext,
  changeSummary,
  claimOrder,
  groupByPerson,
  lastSeen,
  liveRows,
  needsStrip,
  readerHasAgent,
  personMeta,
  sessionDoing,
  sessionPlace,
  sharedHolders,
} from './board-model';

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
 * The live board (console.md): who and which agents work on what right now, and whether anything is in someone's
 * way. People with their sessions and amber batons, a "Needs you" strip, filters in the URL, sheets for sessions
 * and claims, and calm live updates.
 */
@Component({
  selector: 'bt-board-page',
  imports: [AgentMark, Avatar, Banner, Card, ClaimPill, ClaimSheet, Command, Icon, NewProjectDialog, PageHeader, RouterLink, Rows, SessionMark, SessionSheet, Skeleton, Tip, TimeControlButton],
  templateUrl: './board.html',
  // The session rows are global classes of the design system, loaded with the board that uses them.
  styleUrls: ['./board.css', '../../../../../baton-ui/src/styles/screens/sessions.css'],
  encapsulation: ViewEncapsulation.None,
})
export class BoardPage {
  /** Query parameters (router input binding). */
  readonly group = input<string | undefined>(undefined);
  readonly team = input<string | undefined>(undefined);
  readonly person = input<string | undefined>(undefined);
  readonly project = input<string | undefined>(undefined);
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
  protected readonly presenceFailed = signal(false);
  protected readonly loading = signal(true);
  protected readonly slow = signal(false);
  protected readonly blockers = signal<Blockers>(new Map());
  protected readonly needsItems = signal<readonly NeedsInput[]>([]);
  protected readonly waitingItems = signal<readonly WaitingItem[]>([]);
  protected readonly needs = computed(() => needsStrip(this.needsItems(), this.waitingItems(), this.scopeProject()?.id ?? null));
  protected readonly needsLoaded = signal(false);
  /** The reader's devices and connectors; null until read, so the no-agent banner never flashes. */
  private readonly readerDevices = signal<readonly Device[] | null>(null);
  /** Nothing acts for the reader yet: the board offers Connect Claude where Needs you would say nothing waits. */
  protected readonly noAgent = computed(() => {
    const devices = this.readerDevices();
    const report = this.report();
    if (!devices || !report) return false;
    return !readerHasAgent(this.readerId(), {sessions: report.sessions.map((row) => row.session), devices});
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
  protected readonly teams = signal<readonly Team[]>([]);
  protected readonly filtersOpen = signal(false);
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private generation = 0;

  protected readonly byDevice = computed(() => this.group() === 'device');
  private readonly preferences = inject(Preferences);
  /** All projects: asked for in the URL, or the default of admins and auditors who chose no project yet. */
  protected readonly allProjects = computed(
    () => this.project() === 'all' || (!this.project() && !this.preferences.lastProject() && (this.reader.isAdmin() || this.reader.isAuditor())),
  );
  /** The project the board shows: the switcher's, unless the URL names one or asks for all. */
  protected readonly scopeProject = computed(() => {
    if (this.allProjects()) return null;
    const key = this.project();
    return (key ? this.projects.byKey(key) : null) ?? this.projects.current();
  });
  protected readonly scopeName = computed(() => this.scopeProject()?.name ?? this.reader.me()?.organization.name ?? 'your projects');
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
    if (this.loading() && !this.report()) return 'Loading the board…';
    if (this.denied()) return `${this.scopeName()} is visible to its team only`;
    if (this.failure() && !this.report()) return 'The board could not load';
    if (this.newOrganization()) return 'Nothing to show yet';
    if (this.live.state() === 'reconnecting' && this.lastHeard()) return `Showing what baton knew at ${this.lastHeard()}. Reconnecting…`;
    return boardContext({rows: this.rows(), people: this.people(), scope: this.scopeName(), filtered: this.filtered(), past: this.time.moment()});
  });
  protected readonly lastHeard = computed(() => {
    const heard = this.live.lastHeard();
    return heard ? clockWithSeconds(heard, this.zone) : null;
  });
  protected readonly filterCount = computed(() => this.filterChips().filter((chip) => chip.param !== 'project').length);
  protected readonly filterLabel = computed(() => (this.filterCount() ? `Filter, ${this.filterCount()} on` : 'Filter'));
  protected readonly filterWords = computed(() => this.filterChips().map((chip) => chip.label).join(' and '));
  /** People (or devices) as the cards of the board, each with its live sessions. */
  protected readonly groups = computed<BoardGroup[]>(() => {
    if (this.byDevice()) {
      return this.devices().map((device) => ({
        key: device.entry.device.id ?? device.entry.device.name,
        name: device.entry.device.name,
        meta: [device.entry.member?.display_name, device.entry.device.platform].filter(Boolean).join(', ') || null,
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
    // All projects is a scope the switcher does not show: say it, and let the reader go back to the switcher's project.
    const switcher = this.projects.current();
    if (this.allProjects() && switcher) chips.push({label: 'Project: All projects', param: 'project', value: switcher.key});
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
    const project = this.scopeProject();
    return project ? ['/p', ...project.key.split('/'), 'claims'] : null;
  });

  constructor() {
    const destroy = inject(DestroyRef);
    effect(() => {
      // Reload when the scope changes: the project, the team, the grouping or the moment shown.
      this.scopeProject();
      this.team();
      this.byDevice();
      this.time.param();
      if (!this.projects.loaded() && !this.allProjects()) return;
      untracked(() => void this.load());
    });
    const subscriptions: Subscription[] = [
      this.live
        .on('claim.', 'session.', 'presence.digest', 'handoff.', 'status.', 'activity.', 'run.', 'step.', 'lane.')
        .pipe(debounceTime(300))
        .subscribe(() => {
          void this.load(true);
          void this.loadNeeds();
        }),
      merge(this.live.on('inbox.', 'handoff.', 'decision.'))
        .pipe(debounceTime(300))
        .subscribe(() => void this.loadNeeds()),
      this.live.reloads.subscribe(() => void this.load(true).then(() => this.live.caughtUp())),
    ];
    void this.loadNeeds();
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

  protected agentOf(session: Session): string {
    return agentName(session.agent);
  }

  /** "on ben-xps", "connector", "on the web". */
  protected deviceWords(session: Session): string {
    switch (session.device.kind) {
      case 'connector':
        return 'connector';
      case 'cloud':
        return 'on the web';
      case 'local':
        return `on ${session.device.name}`;
      default:
        return '';
    }
  }

  protected readonly ordered = claimOrder;

  protected place(session: Session) {
    return sessionPlace(session, this.scopeProject()?.key ?? null);
  }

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
          ? firstValueFrom(this.api.get('/v1/presence', {query: {project: project?.id, as_of: asOf}})).catch(() => {
              this.presenceFailed.set(true);
              return null;
            })
          : Promise.resolve(null),
      ]);
      const report = answer.body as WhoReport;
      this.time.answeredWith(answer.asOf, answer.position);
      const [parked, handoffs] = await Promise.all([this.loadParked(project?.id), this.loadHandoffs(report)]);
      if (generation !== this.generation) return;
      if (presence) this.presenceFailed.set(false);
      this.parked.set(parked);
      this.handoffs.set(handoffs);
      this.report.set(report);
      this.presence.set(presence);
      this.failure.set(null);
      await this.loadBlockers(report, generation);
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
      this.readerDevices.set((await firstValueFrom(this.api.get('/v1/devices', {query: {member: 'me', limit: 50}}))).items);
    } catch {
      // Unknown is not "none": without the answer the board shows no banner.
      this.readerDevices.set(null);
    }
  }

  /** The Needs you strip and the reader's own conflict, from the reader's inbox and the records behind it. */
  private async loadNeeds(): Promise<void> {
    let items: readonly InboxItem[];
    try {
      items = (await firstValueFrom(this.api.get('/v1/inbox', {query: {done: false, limit: 50}}))).items;
    } catch {
      this.needsItems.set([]);
      return;
    }
    const readerId = this.readerId();
    const at = (iso: string) => absoluteTime(new Date(iso), this.clock.now(), this.zone);
    const resolved = await Promise.all(
      items.map(async (item): Promise<{row: NeedsInput; conflict?: ReaderConflict} | null> => {
        const base = {id: item.id, createdAt: item.created_at, link: ['/inbox', item.id] as const, project: item.project?.id ?? null};
        try {
          switch (item.kind) {
            case 'contention': {
              const conflict = await this.conflictOf(item);
              if (!conflict) return null;
              const project = item.project?.key;
              const words = conflict.words;
              return {
                conflict: words,
                row: {
                  ...base,
                  kind: 'contention',
                  icon: 'triangle-alert',
                  title: `Your agent waits for ${words.asked}`,
                  meta: `${words.holder} holds it${words.heldAs && words.heldAs !== words.asked ? ` as part of ${words.heldAs}` : ''}${words.until ? ` until ${words.until}` : ''}`,
                  claims: conflict.claims,
                  action: 'Open the claims map',
                  link: project ? ['/p', ...project.split('/'), 'claims'] : ['/inbox', item.id],
                  query: conflict.blocker ? {claim: conflict.blocker} : undefined,
                  due: null,
                  short: 'your conflict',
                },
              };
            }
            case 'handoff': {
              const handoff = await firstValueFrom(this.api.get('/v1/handoffs/{handoffId}', {path: {handoffId: item.ref}}));
              if (handoff.state !== 'proposed' && handoff.state !== 'acknowledged') return null;
              const sender = handoff.sender.member?.display_name ?? 'Someone';
              const what = handoff.items[0] ?? (handoff.claims.length ? resourceWords(handoff.claims[0].resource).label : 'their work');
              return {
                row: {
                  ...base,
                  kind: 'handoff',
                  icon: 'send',
                  title: `${firstName(sender)} hands you ${what}`,
                  meta: `${sender}, expires ${relativeTime(new Date(handoff.expires_at.at), this.clock.now())}`,
                  claims: handoff.claims.slice(0, 2),
                  action: 'Review the handoff',
                  due: handoff.expires_at.at,
                  short: `${possessive(sender)} handoff`,
                },
              };
            }
            case 'request': {
              const request = await firstValueFrom(this.api.get('/v1/requests/{requestId}', {path: {requestId: item.ref}}));
              if (request.state !== 'open') return null;
              const from = request.from.member?.display_name ?? 'Someone';
              if (request.kind === 'take') {
                // The inbox names the work: "Asked to take Source review for FR fees".
                const work = item.summary.replace(/^Asked to take\s+/, '');
                return {
                  row: {...base, kind: 'take', icon: 'hand', title: `${firstName(from)} asks to take ${work}`, meta: `${from}, open until ${at(request.due_at)}`, quote: request.text?.text || null, action: 'Answer', due: request.due_at, short: `${possessive(from)} request to take work`},
                };
              }
              if (request.kind === 'question' || request.kind === 'review') {
                const [question, ...rest] = request.text.text.split(/(?<=[?.])\s+/);
                const title = request.kind === 'review' ? `${firstName(from)} asks for your review` : question;
                return {
                  row: {...base, kind: 'question', icon: 'circle-question-mark', title, meta: `${from} asks, due ${at(request.due_at)}`, quote: request.kind === 'review' ? request.text.text : rest.join(' ') || null, action: 'Answer', due: request.due_at, short: `${possessive(from)} ${request.kind === 'review' ? 'review request' : 'question'}`},
                };
              }
              if (request.kind !== 'handoff') return null;
              const subject = request.subject ?? '';
              const claimId = subject.startsWith('claim:') ? subject.slice('claim:'.length) : null;
              const held = claimId ? await firstValueFrom(this.api.get('/v1/claims/{claimId}', {path: {claimId}})).catch(() => null) : null;
              const what = held ? resourceWords(held.resource).label : subject || 'your claim';
              const waiting = held
                ? this.rows()
                    .flatMap((row) => row.claims)
                    .find((claim) => claim.state === 'waiting' && claim.resource_key === held.resource_key && claim.holder.member?.id === request.from.member?.id)
                : undefined;
              const place = waiting?.queue_position ? `${ordinal(waiting.queue_position)} in line` : 'asks';
              return {
                row: {
                  ...base,
                  kind: 'request',
                  icon: 'hourglass',
                  title: `${firstName(from)} waits for ${what}`,
                  meta: `${from}, ${place} since ${at(request.created_at)}`,
                  claims: held ? [held] : [],
                  quote: held ? null : request.text?.text,
                  action: 'Hand it over',
                  due: request.due_at,
                  short: `${possessive(from)} request`,
                },
              };
            }
            case 'decision': {
              const decision = await firstValueFrom(this.api.get('/v1/decisions/{decisionId}', {path: {decisionId: item.ref}}));
              if (decision.mode !== 'guided' || decision.state !== 'open' || (decision.addressee && decision.addressee.id !== readerId)) return null;
              const asker = decision.question.author?.display_name ?? 'Someone';
              const [question, ...rest] = decision.question.text.split(/(?<=\?)\s+/);
              return {
                row: {
                  ...base,
                  kind: 'decision',
                  icon: 'circle-question-mark',
                  title: question,
                  meta: `${asker} asks, ${relativeTime(new Date(decision.created_at), this.clock.now())}`,
                  quote: rest.join(' ') || null,
                  action: 'Answer',
                  due: null,
                  short: `${possessive(asker)} decision`,
                },
              };
            }
            case 'approval': {
              // The summary says the ask, then who asks and when: "Approve step 5, desk research. Ana Ruiz, …, due 17:00."
              const [ask, ...rest] = item.summary.split(/(?<=\.)\s+/);
              const title = ask.replace(/\.$/, '');
              return {
                row: {...base, kind: 'approval', icon: 'badge-check', title, meta: rest.join(' ').replace(/\.$/, '') || relativeTime(new Date(item.created_at), this.clock.now()), action: 'Review the step', due: null, short: 'an approval'},
              };
            }
            default:
              return null;
          }
        } catch {
          return null;
        }
      }),
    );
    const found = resolved.filter((entry): entry is {row: NeedsInput; conflict?: ReaderConflict} => !!entry);
    const shortOf = new Map(found.map((entry) => [entry.row.id, entry.row.short]));
    this.waitingItems.set(
      items.filter((item) => WAITING_KINDS.has(item.kind)).map((item) => ({id: item.id, short: shortOf.get(item.id) ?? withArticle(inboxKind(item.kind).label.toLowerCase())})),
    );
    this.needsItems.set(found.map((entry) => entry.row));
    this.readerConflict.set(found.find((entry) => entry.conflict)?.conflict ?? null);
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
      asked: claimPattern(asked),
      holder: blocker.holder.member?.display_name ?? 'someone',
      heldAs: claimPattern(blocker),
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
          const name = gone?.session.member?.display_name;
          this.announcer.announce(name ? `${name}’s session ended.` : 'The session ended.');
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
