import {Component, ElementRef, Injector, afterNextRender, computed, effect, inject, input, output, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {
  AgentMark,
  AuthoredTextBlock,
  Banner,
  ClaimPill,
  Clock,
  READER_TIME_ZONE,
  ReasonDialog,
  type ReasonDialogResult,
  Sheet,
  StateChip,
  Time,
  Toasts,
  absoluteTime,
  agentName,
  Avatar,
  isDirectSession,
  sessionTitle,
  chipFor,
  count,
  firstName,
  possessive,
  problemSentence,
  problemSlug,
  shortSpan,
  trustChip,
  type Claim,
  type Handoff,
  type Session,
} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../core/api';
import {ConsoleSession} from '../core/session';
import {TimeControl} from '../core/time-control';
import {carriedLine, holdsNow, receiverName, waiterGetsWhenEnded} from './end-words';
import {historyLink} from '../core/routes';
import {runStepFacts, sheetSubAgents, type StepFacts} from './sub-agents';

interface Loaded {
  readonly session: Session;
  readonly claims: readonly Claim[];
  /** The queues of this session's claims that someone waits for, by claim id. */
  readonly queues: ReadonlyMap<string, readonly Claim[]>;
  /** The pending handoffs that carry some of its claims, by handoff id. */
  readonly handoffs: ReadonlyMap<string, Handoff>;
  /** The running steps its sub-agents run, from its run. */
  readonly steps: ReadonlyMap<string, StepFacts>;
}

/**
 * A session in a side sheet: what it does now, its latest status, its claims, its times and trust, and the way to
 * stop it (End session…) for its own member and for admins.
 */
@Component({
  selector: 'bt-session-sheet',
  imports: [AgentMark, AuthoredTextBlock, Avatar, Banner, ClaimPill, ReasonDialog, RouterLink, Sheet, StateChip, Time],
  templateUrl: './session-sheet.html',
  styleUrl: './session-sheet.css',
})
export class SessionSheet {
  protected readonly historyOf = historyLink;
  readonly sessionId = input.required<string | null>();
  /** Where the focus goes once it loads: a sub-agent's lane id, or "sub-agents" for the Sub-agents heading. */
  readonly focus = input<string | null>(null);
  protected readonly time = inject(TimeControl);
  protected readonly actionsOff = computed(() => {
    const moment = this.time.moment();
    return moment ? `No actions while you look at ${moment}.` : null;
  });
  readonly closed = output<void>();
  readonly openClaim = output<Claim>();
  readonly sessionEnded = output<string>();

  private readonly api = inject(BatonApi);
  private readonly reader = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly endDialog = viewChild<ReasonDialog>('endDialog');
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  protected readonly loaded = signal<Loaded | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly busy = signal(false);
  protected readonly endError = signal<string | null>(null);
  protected readonly alreadyEnded = signal<string | null>(null);
  private endKey = newIdempotencyKey();

  protected readonly open = computed(() => this.sessionId() !== null);
  protected readonly session = computed(() => this.loaded()?.session ?? null);
  protected readonly title = computed(() => {
    const session = this.session();
    return session ? sessionTitle(session) : 'Session';
  });
  protected readonly stateChip = computed(() => chipFor('session', this.session()?.state));
  protected readonly agentLabel = computed(() => agentName(this.session()?.agent));
  /**
   * The person herself in the console or a terminal (host_kind direct), never an agent (D726): the sheet shows her
   * circle, no agent badge. Each branch of the mark is one element, so the sheet projects it into its head.
   */
  protected readonly direct = computed(() => {
    const session = this.session();
    return !!session && isDirectSession(session);
  });
  protected readonly readerId = computed(() => this.reader.me()?.member.id ?? null);
  /** "acme-analytics › sales.orders", or the project's key and branch for a coding session from before sources. */
  protected readonly placeWords = computed(() => {
    const session = this.session();
    if (!session) return '';
    const place = session.place;
    if (place?.source) return [place.source.name, place.part?.label].filter(Boolean).join(' › ');
    return [session.project?.key, session.branch].filter(Boolean).join(' › ') || 'No source yet';
  });
  protected readonly trust = computed(() => trustChip(this.session()?.trust));
  protected readonly own = computed(() => {
    const session = this.session();
    return !!session && session.member?.id === this.reader.me()?.member.id;
  });
  protected readonly canEnd = computed(() => {
    const session = this.session();
    return !!session && session.state !== 'ended' && (this.own() || this.reader.isAdmin());
  });
  protected readonly memberName = computed(() => this.session()?.member?.display_name ?? 'its member');
  /** "in a handoff to you until 02:00" on the bar of a claim a pending handoff carries, as on the board. */
  protected readonly handoffOf = (claim: Claim) => {
    const handoff = claim.carried_by ? this.loaded()?.handoffs.get(claim.carried_by) : undefined;
    return handoff ? {to: receiverName(handoff, this.reader.me()?.member.id ?? null), until: handoff.expires_at.at} : null;
  };
  /** When the earliest handoff that carries some of its claims expires, for the Lease line. */
  protected readonly handoffUntil = computed(() => {
    const ends = [...(this.loaded()?.handoffs.values() ?? [])].map((handoff) => handoff.expires_at.at).sort();
    return ends[0] ?? null;
  });
  protected readonly lastSeen = computed(() => {
    const session = this.session();
    if (!session) return '';
    const seconds = Math.max(0, Math.round((this.clock.now().getTime() - new Date(session.last_seen_at).getTime()) / 1000));
    return `${shortSpan(seconds)} ago`;
  });
  protected readonly heading = computed(() => {
    const session = this.session();
    if (!session) return '';
    return this.own() ? `End your session on ${session.device.name}?` : `End ${possessive(this.memberName())} session on ${session.device.name}?`;
  });
  protected readonly lead = computed(() => {
    const session = this.session();
    if (!session) return '';
    const started = absoluteTime(new Date(session.started_at), this.clock.now(), this.zone);
    const state = session.state === 'stale' ? 'stale' : session.state === 'idle' ? 'idle' : 'active now';
    return `${this.title().split(' on ')[0]}, started ${started}, ${state} (last seen ${this.lastSeen()}).`;
  });
  protected readonly consequences = computed(() => {
    const loaded = this.loaded();
    if (!loaded) return [];
    const session = loaded.session;
    const first = firstName(this.memberName());
    const readerId = this.reader.me()?.member.id ?? null;
    const lines: string[] = [];
    const held = loaded.claims.filter((claim) => claim.state === 'granted');
    const carried = held.filter((claim) => claim.carried_by && loaded.handoffs.has(claim.carried_by));
    const released = held.filter((claim) => !carried.includes(claim));
    if (this.own()) {
      if (released.length) lines.push('Your claims are released now.');
      else if (!carried.length) lines.push('You hold no claims in this session.');
    } else if (released.length) {
      lines.push(`Its ${count(released.length, 'claim')} ${released.length === 1 ? 'is' : 'are'} released now.`);
    } else if (!carried.length) {
      lines.push('It holds no claims, so nothing is released.');
    }
    for (const claim of released) {
      const gets = waiterGetsWhenEnded(loaded.queues.get(claim.id) ?? []);
      if (gets) lines.push(gets);
    }
    for (const [id, handoff] of loaded.handoffs) {
      const claims = carried.filter((claim) => claim.carried_by === id);
      if (!claims.length) continue;
      const waiter = claims.map((claim) => waiterGetsWhenEnded(loaded.queues.get(claim.id) ?? [])).find((line) => !!line) ?? null;
      lines.push(carriedLine(claims, handoff, readerId, absoluteTime(new Date(handoff.expires_at.at), this.clock.now(), this.zone), waiter));
    }
    const activity = session.current_activity;
    if (activity && activity.state === 'running') lines.push(`Its running activity “${activity.title}” is marked abandoned.`);
    if (session.run) lines.push(`Its progress run is kept as orphaned; ${this.own() ? 'you can' : `${first} can`} carry it into a new session.`);
    if (!this.own()) lines.push(`${first} is told in the inbox, with your reason.`);
    return lines;
  });

  constructor() {
    effect(() => {
      const id = this.sessionId();
      untracked(() => {
        this.loaded.set(null);
        this.failure.set(null);
        this.alreadyEnded.set(null);
        if (id) void this.load(id);
      });
    });
  }

  protected async load(id: string): Promise<void> {
    try {
      const [session, claims] = await Promise.all([
        firstValueFrom(this.api.get('/v1/sessions/{sessionId}', {path: {sessionId: id}})),
        firstValueFrom(this.api.get('/v1/claims', {query: {holder: id, live: true, limit: 200}})).then((page) => page.items),
      ]);
      const waited = claims.filter((claim) => claim.state === 'granted' && claim.queue_length > 0);
      const queues = new Map<string, readonly Claim[]>();
      const handoffs = new Map<string, Handoff>();
      const carriers = [...new Set(claims.map((claim) => claim.carried_by).filter((id): id is string => !!id))];
      await Promise.all(
        carriers.map(async (handoffId) => {
          try {
            const handoff = await firstValueFrom(this.api.get('/v1/handoffs/{handoffId}', {path: {handoffId}}));
            if (handoff.state === 'proposed' || handoff.state === 'acknowledged') handoffs.set(handoffId, handoff);
          } catch {
            // A handoff the reader cannot read: its claims are described as released, the server decides.
          }
        }),
      );
      await Promise.all(
        waited.map(async (claim) => {
          try {
            queues.set(claim.id, await firstValueFrom(this.api.get('/v1/claims/{claimId}/queue', {path: {claimId: claim.id}})));
          } catch {
            queues.set(claim.id, []);
          }
        }),
      );
      const steps = await this.laneSteps(session);
      if (this.sessionId() !== id) return;
      this.loaded.set({session, claims, queues, handoffs, steps});
      this.focusSubAgent();
    } catch (error) {
      if (this.sessionId() === id) this.failure.set(toApiError(error));
    }
  }

  protected failureText(): string {
    const failure = this.failure();
    if (!failure) return '';
    if (failure.status === 404) return 'This session no longer exists, or you cannot see it.';
    if (failure.status === 403) return 'You can see sessions only in projects you can see.';
    return 'baton could not load this session. Try again in a moment.';
  }

  protected openEnd(): void {
    this.endError.set(null);
    this.alreadyEnded.set(null);
    this.endKey = newIdempotencyKey();
    this.endDialog()?.open();
  }

  protected async confirmEnd(result: ReasonDialogResult): Promise<void> {
    const loaded = this.loaded();
    if (!loaded) return;
    this.busy.set(true);
    this.endError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/sessions/{sessionId}:end', {
          path: {sessionId: loaded.session.id},
          body: this.own() ? {reason: 'cli', ...(result.reason ? {outcome: result.reason} : {})} : {reason: 'admin', admin_reason: result.reason},
          idempotencyKey: this.endKey,
        }),
      );
      this.endDialog()?.close();
      const held = loaded.claims.filter((claim) => claim.state === 'granted');
      const carried = held.filter((claim) => claim.carried_by && loaded.handoffs.has(claim.carried_by));
      const released = held.filter((claim) => !carried.includes(claim));
      const holders = released.map((claim) => holdsNow(loaded.queues.get(claim.id) ?? [])).filter((line): line is string => !!line);
      const parts: string[] = [];
      if (released.length) parts.push(`${count(released.length, 'claim')} released${holders.length ? `; ${holders.join(' ')}` : '.'}`);
      const firstHandoff = carried[0]?.carried_by ? loaded.handoffs.get(carried[0].carried_by) : undefined;
      if (firstHandoff) {
        const sender = possessive(firstName(firstHandoff.sender.member?.display_name ?? 'the sender'));
        const subject = carried.length === 1 ? 'Its claim stays' : `Its ${count(carried.length, 'claim')} stay`;
        parts.push(`${subject} in ${sender} handoff to ${receiverName(firstHandoff, this.reader.me()?.member.id ?? null)}.`);
      }
      this.toasts.show(`Session ended. ${parts.length ? parts.join(' ') : 'It held no claims.'}`);
      this.sessionEnded.emit(loaded.session.id);
      this.closed.emit();
    } catch (error) {
      const failure = toApiError(error);
      if (failure.problem && problemSlug(failure.problem) === 'transition-not-allowed') {
        this.endDialog()?.close();
        this.alreadyEnded.set('This session ended already. Nothing changed.');
        await this.load(loaded.session.id);
      } else {
        this.endError.set(this.endFailure(failure));
      }
    } finally {
      this.busy.set(false);
    }
  }

  private endFailure(failure: ApiError): string {
    if (failure.unreachable) return 'baton did not answer, so the session is still live. Try again in a moment.';
    if (failure.status === 403) return 'Only organization admins can end another member’s session.';
    if (failure.problem && problemSlug(failure.problem) === 'reason-required') return `Write at least 10 characters, so ${firstName(this.memberName())} knows why.`;
    return failure.problem ? problemSentence(failure.problem) : 'baton could not end the session. Try again in a moment.';
  }

  /** Its sub-agents, live then ended, each named by its label and its step's words, never an id (D932). */
  protected readonly subAgents = computed(() => {
    const loaded = this.loaded();
    return loaded ? sheetSubAgents(loaded.session, loaded.steps, (at) => absoluteTime(at, this.clock.now(), this.zone)) : null;
  });

  /** The steps its live sub-agents run, from the run the session runs: one read, only when a sub-agent names a step. */
  private async laneSteps(session: Session): Promise<ReadonlyMap<string, StepFacts>> {
    const runId = session.run?.id;
    if (!runId || !(session.lanes ?? []).some((lane) => !lane.ended_at && lane.step)) return new Map();
    try {
      const run = await firstValueFrom(this.api.get('/v1/runs/{runId}', {path: {runId}}));
      return runStepFacts(run, session.project?.id ?? null);
    } catch {
      return new Map();
    }
  }

  /** A sub-agent's line on Live opened the sheet: the focus goes to that sub-agent, or to Sub-agents, once it shows. */
  private focusSubAgent(): void {
    const focus = untracked(this.focus);
    if (!focus) return;
    afterNextRender(
      () => {
        const root = this.host.nativeElement;
        const target = focus === 'sub-agents' ? root.querySelector<HTMLElement>('#sub-agents-title') : root.querySelector<HTMLElement>(`[data-lane="${CSS.escape(focus)}"]`);
        (target ?? root.querySelector<HTMLElement>('#sub-agents-title'))?.focus();
      },
      {injector: this.injector},
    );
  }
}
