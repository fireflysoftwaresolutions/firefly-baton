import {Component, Injector, afterNextRender, computed, effect, inject, input, output, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {
  AttributionLine,
  AuthoredTextBlock,
  Banner,
  BusyButton,
  Clock,
  FailureLine,
  Icon,
  LiveAnnouncer,
  READER_TIME_ZONE,
  ReasonDialog,
  type ReasonDialogResult,
  Time,
  Toasts,
  absoluteTime,
  agentOnDevice,
  isDirect,
  claimInSentence,
  claimsInSentence,
  claimPattern,
  claimStyle,
  firstName,
  problemSentence,
  problemSlug,
  said,
  saidFor,
  relativeTime,
  shortSpan,
  type Claim,
  type Handoff,
  type Project,
  type Said,
  type Session,
} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../core/api';
import {ConsoleSession} from '../core/session';
import {TimeControl} from '../core/time-control';
import {endedHow, holderFirst, holderPossessive, waiterGets, waiterHoldsNow} from './claim-words';
import {historyLink} from '../core/routes';

interface Loaded {
  readonly claim: Claim;
  readonly queue: readonly Claim[];
  readonly session: Session | null;
  readonly enforcement: 'advise' | 'enforce' | null;
  /** The handoff that carries the claim, or that it was parked from. */
  readonly handoff: Handoff | null;
}

/**
 * A claim's details, in the claim's sheet beside the board or the claims map: who holds it and why, since and until
 * when, the fencing token, the queue in order, and the actions the reader may take: release their own, ask for a
 * handoff, or break it. While a past moment is shown it offers none; the sheet says why.
 */
@Component({
  selector: 'bt-claim-detail',
  imports: [AttributionLine, AuthoredTextBlock, Banner, BusyButton, FailureLine, Icon, ReasonDialog, RouterLink, Time],
  templateUrl: './claim-detail.html',
  styleUrl: './claim-detail.css',
})
export class ClaimDetail {
  /** The claim's project's History, where Trace it opens. */
  protected readonly historyOf = computed(() => historyLink(this.project()?.key ?? null));
  readonly claimId = input.required<string | null>();
  /** The project the claim belongs to, for its name, its policy and the reader's role. */
  readonly project = input<Project | null>(null);
  /** Shown on the board, where the claims map is one link away. */
  readonly mapLink = input<readonly string[] | null>(null);
  /** A change the reader made (release, break): the page reloads what it shows. */
  readonly changed = output<{readonly claimId: string; readonly holderNow: string | null}>();

  private readonly api = inject(BatonApi);
  private readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly breakDialog = viewChild<ReasonDialog>('breakDialog');
  private readonly injector = inject(Injector);
  protected readonly time = inject(TimeControl);
  /** The `as_of` of the URL, kept on links to the claims map and the trace while a past moment is shown. */
  protected readonly asOf = computed(() => {
    const asOf = this.time.asOf();
    return !asOf ? null : asOf.kind === 'time' ? asOf.at.toISOString() : String(asOf.position);
  });

  readonly loaded = signal<Loaded | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly busy = signal(false);
  protected readonly breakError = signal<string | Said | null>(null);
  protected readonly needsConfirmation = signal(false);
  protected readonly actionError = signal<string | Said | null>(null);
  protected readonly asking = signal(false);
  protected readonly askText = signal('');
  protected readonly askError = signal<string | Said | null>(null);
  private breakKey = newIdempotencyKey();
  private askKey = newIdempotencyKey();

  readonly claim = computed(() => this.loaded()?.claim ?? null);
  readonly pattern = computed(() => {
    const claim = this.claim();
    return claim ? claimInSentence(claim) : '';
  });
  readonly style = computed(() => {
    const claim = this.claim();
    return claim ? claimStyle(claim) : 'exclusive';
  });
  /** The state word of a claim that ended: "Released", "Broken", "Ended". */
  readonly endedLabel = computed(() => {
    const state = this.claim()?.state;
    return state === 'released' ? 'Released' : state === 'broken' ? 'Broken' : state === 'transferred' ? 'Handed over' : 'Ended';
  });
  readonly live = computed(() => {
    const state = this.claim()?.state;
    return state === 'granted' || state === 'waiting';
  });
  protected readonly ownClaim = computed(() => this.claim()?.holder.member?.id === this.session.me()?.member.id);
  protected readonly canBreak = computed(() => this.project()?.your_role === 'maintainer' || this.session.isAdmin());
  protected readonly projectName = computed(() => this.project()?.name ?? 'this project');
  protected readonly archived = computed(() => this.project()?.status === 'archived');
  protected readonly endedLine = computed(() => {
    const claim = this.claim();
    if (!claim || this.live()) return null;
    const at = claim.ended_at ? absoluteTime(new Date(claim.ended_at), this.clock.now(), this.zone) : null;
    return at ? `This claim ended at ${at}: ${endedHow(claim)}.` : `This claim ended: ${endedHow(claim)}.`;
  });

  /** The holder's session as the break dialog needs it: active or idle needs the box, stale says how long. */
  protected readonly holderState = computed(() => {
    const loaded = this.loaded();
    const state = loaded?.session?.state ?? loaded?.claim.holder.session?.state ?? null;
    const lastSeen = loaded?.session?.last_seen_at ?? null;
    const silence = lastSeen ? shortSpan(Math.max(0, Math.round((this.clock.now().getTime() - new Date(lastSeen).getTime()) / 1000))) : null;
    return {state, silence};
  });
  /** A chat or Cowork session through the connector renews by its calls, not by heartbeats (ADR 0040). */
  protected readonly callsBaton = computed(() => {
    const loaded = this.loaded();
    if (!loaded) return false;
    return loaded.claim.lease_class === 'connector' || (loaded.session?.device ?? loaded.claim.holder.device)?.kind === 'connector';
  });
  /** A path in a repository: its fencing token is a fact its reader acts on; any other part keeps it for agents. */
  protected readonly repositoryPath = computed(() => {
    const claim = this.loaded()?.claim;
    return !!claim && claim.resource.kind === 'path' && (!claim.source || claim.source.kind === 'git');
  });
  /** Who keeps a claim on any other part alive, in Until's words: "Claude Cowork", or the person herself. */
  protected readonly keptBy = computed(() => {
    const loaded = this.loaded();
    if (!loaded) return '';
    const agent = loaded.session?.agent ?? loaded.claim.holder.agent;
    return isDirect(agent) ? holderFirst(loaded.claim) : agentOnDevice(agent, loaded.session?.device ?? loaded.claim.holder.device);
  });
  /**
   * A stale holder's warning, first on the sheet (console.md, In use): that its session stopped sending heartbeats, or
   * stopped calling baton for a chat or Cowork session, whose agent was last seen when, and when the claim lapses by
   * itself. None for a claim a handoff carries, which follows the handoff, not the heartbeats.
   */
  protected readonly staleWarning = computed(() => {
    const loaded = this.loaded();
    const claim = loaded?.claim;
    if (!claim || claim.state !== 'granted' || claim.carried_by || this.holderState().state !== 'stale') return null;
    const now = this.clock.now();
    const holderAgent = loaded.session?.agent ?? claim.holder.agent;
    const where = agentOnDevice(holderAgent, loaded.session?.device ?? claim.holder.device);
    // The person herself in a terminal or the console is named by her session, never as an agent (D726).
    const agent = isDirect(holderAgent) ? `session ${where}` : where;
    const lastSeen = loaded.session?.last_seen_at;
    const seen = lastSeen ? `${holderPossessive(claim)} ${agent} was last seen at ${absoluteTime(new Date(lastSeen), now, this.zone)}.` : null;
    const end = claim.lease_end ? new Date(claim.lease_end.at) : null;
    const lapses = !end ? null : end > now ? `The claim lapses by itself at ${absoluteTime(end, now, this.zone)}, ${relativeTime(end, now)}.` : 'The claim lapses by itself now.';
    const heading = this.callsBaton() ? 'Its session stopped calling baton' : 'Its session stopped sending heartbeats';
    return {heading, body: [seen, lapses].filter(Boolean).join(' ')};
  });
  protected readonly breakWarning = computed(() => {
    const claim = this.claim();
    if (!claim) return undefined;
    const first = holderFirst(claim);
    const {state, silence} = this.holderState();
    if (state === 'active' || state === 'idle') {
      const seen = silence ? ` (last seen ${silence} ago)` : '';
      return `${first}’s session is ${state} now${seen}. ${first} may be editing these files.`;
    }
    if (state === 'stale' && this.callsBaton()) return `${first}’s session stopped calling baton.`;
    if (state === 'stale') return `${first}’s session is stale${silence ? ` (no heartbeat for ${silence})` : ''}.`;
    return undefined;
  });
  protected readonly confirmLabel = computed(() => {
    const claim = this.claim();
    const {state} = this.holderState();
    if (!claim) return undefined;
    if (state === 'active' || state === 'idle' || this.needsConfirmation()) return `Break it even though ${holderFirst(claim)}’s session is ${state === 'idle' ? 'idle' : 'active'}`;
    return undefined;
  });
  protected readonly breakConsequences = computed(() => {
    const loaded = this.loaded();
    if (!loaded) return [];
    const claim = loaded.claim;
    const first = holderFirst(claim);
    const project = this.projectName();
    const lines: string[] = [];
    if (claim.lease_class === 'parked') {
      lines.push(`${this.holderName(claim)}’s parked claim ends; ${first}’s next session in ${project} adopts nothing for it.`);
    } else {
      const token = claim.fencing_token ? `fencing token ${claim.fencing_token}` : 'fencing token';
      if (loaded.enforcement === 'advise') {
        lines.push(`${first}’s ${token} stops working at once. ${project} warns on conflicts (advise), so ${first}’s next edit there gets a warning.`);
      } else if (loaded.enforcement === 'enforce') {
        lines.push(`${first}’s ${token} stops working at once; ${first}’s next edit there is refused.`);
      } else {
        lines.push(`${first}’s ${token} stops working at once.`);
      }
      lines.push(`${first}’s files are not changed; only the claim ends.`);
    }
    lines.push(waiterGets(loaded.queue) ?? `No one waits for it: ${claimInSentence(claim)} is free once the claim ends.`);
    const carried = this.carriedIn();
    if (carried) {
      const rest = carried.handoff.claims.filter((other) => other.id !== claim.id);
      lines.push(`It leaves ${first}’s handoff to ${carried.receiver}, which then carries ${rest.length ? `only ${claimsInSentence(rest)}` : 'no claims'}.`);
    }
    lines.push(`${first} is told in the inbox and at the session’s next call, with your reason.`);
    return lines;
  });
  /** The pending handoff that carries the claim, and its receiver in words ("you", "Lea Park"). */
  readonly carriedIn = computed(() => {
    const loaded = this.loaded();
    const handoff = loaded?.handoff;
    if (!loaded?.claim.carried_by || !handoff || (handoff.state !== 'proposed' && handoff.state !== 'acknowledged')) return null;
    const toReader = handoff.receiver.member?.id === this.session.me()?.member.id;
    const receiver = toReader ? 'you' : handoff.receiver.member?.display_name ?? handoff.receiver.team?.name ?? 'its receiver';
    return {handoff, toReader, receiver};
  });
  /** "In Ana’s handoff to you, sent at 10:00. It follows the handoff, not Ana’s heartbeats: …". */
  protected readonly carriedText = computed(() => {
    const carried = this.carriedIn();
    const claim = this.claim();
    if (!carried || !claim) return null;
    const first = holderFirst(claim);
    const sent = absoluteTime(new Date(carried.handoff.created_at), this.clock.now(), this.zone);
    const head = `In ${first}’s handoff to ${carried.receiver}, sent at ${sent}. It follows the handoff, not ${first}’s heartbeats`;
    return carried.toReader
      ? `${head}: accepting moves it to you; a decline or expiry sends it back to ${first}’s session.`
      : `${head}.`;
  });
  /** "It is in Ana’s handoff to Lea Park, so it cannot be asked for now." for anyone but the receiver (R35.11). */
  protected readonly carriedNote = computed(() => {
    const carried = this.carriedIn();
    const claim = this.claim();
    if (!carried || carried.toReader || !claim) return null;
    return `It is in ${holderFirst(claim)}’s handoff to ${carried.receiver}, so it cannot be asked for now.`;
  });
  /** "Parked for Lea Park until Lea’s next session in Payments, until 18:42". */
  protected readonly parkedText = computed(() => {
    const claim = this.claim();
    if (!claim || claim.lease_class !== 'parked') return null;
    const until = claim.lease_end ? `, until ${absoluteTime(new Date(claim.lease_end.at), this.clock.now(), this.zone)}` : '';
    return `Parked for ${this.holderName(claim)} until ${holderFirst(claim)}’s next session in ${this.projectName()}${until}`;
  });
  protected readonly askDefault = computed(() => `Could you hand ${this.pattern()} to me when you reach a stopping point?`);

  constructor() {
    effect(() => {
      const id = this.claimId();
      untracked(() => {
        this.loaded.set(null);
        this.failure.set(null);
        this.actionError.set(null);
        this.asking.set(false);
        if (id) void this.load(id);
      });
    });
  }

  /** Reads the claim again, after a live change. */
  refresh(): void {
    const id = this.claimId();
    if (id) void this.load(id);
  }

  protected async load(id: string): Promise<void> {
    try {
      const claim = await firstValueFrom(this.api.get('/v1/claims/{claimId}', {path: {claimId: id}}));
      const live = claim.state === 'granted' || claim.state === 'waiting';
      const handoffId = claim.carried_by ?? claim.parked_from_handoff ?? null;
      const [queue, session, policy, handoff] = await Promise.all([
        live && claim.queue_length > 0 ? firstValueFrom(this.api.get('/v1/claims/{claimId}/queue', {path: {claimId: id}})).catch(() => [] as Claim[]) : Promise.resolve([] as Claim[]),
        claim.holder.session ? firstValueFrom(this.api.get('/v1/sessions/{sessionId}', {path: {sessionId: claim.holder.session.id}})).catch(() => null) : Promise.resolve(null),
        claim.project ? firstValueFrom(this.api.get('/v1/projects/{projectId}/policy', {path: {projectId: claim.project}})).catch(() => null) : Promise.resolve(null),
        handoffId ? firstValueFrom(this.api.get('/v1/handoffs/{handoffId}', {path: {handoffId}})).catch(() => null) : Promise.resolve(null),
      ]);
      if (this.claimId() !== id) return;
      this.loaded.set({claim, queue, session, enforcement: policy?.effective.enforcement ?? null, handoff});
    } catch (error) {
      if (this.claimId() === id) this.failure.set(toApiError(error));
    }
  }

  protected failureText(): string {
    const failure = this.failure();
    if (!failure) return '';
    if (failure.status === 404) return 'This claim no longer exists, or you cannot see it.';
    if (failure.status === 403) return `You can see claims only in projects you can see.`;
    return 'baton could not load this claim. Try again in a moment.';
  }

  protected openBreak(): void {
    this.breakError.set(null);
    this.needsConfirmation.set(false);
    this.breakKey = newIdempotencyKey();
    this.breakDialog()?.open();
  }

  protected async confirmBreak(result: ReasonDialogResult): Promise<void> {
    const loaded = this.loaded();
    if (!loaded) return;
    this.busy.set(true);
    this.breakError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/claims/{claimId}:break', {
          path: {claimId: loaded.claim.id},
          body: {reason: result.reason, confirm_active: result.confirmed},
          idempotencyKey: this.breakKey,
        }),
      );
      this.breakDialog()?.close();
      const holderNow = waiterHoldsNow(loaded.queue);
      this.toasts.show(holderNow ? `Claim broken. ${holderNow}` : `Claim broken. ${claimInSentence(loaded.claim)} is free.`);
      this.announcer.announce(
        holderNow ? `Claim on ${claimInSentence(loaded.claim)} broken. ${holderNow.replace(/ now\.$/, '.')}` : `Claim on ${claimInSentence(loaded.claim)} broken.`,
      );
      this.changed.emit({claimId: loaded.claim.id, holderNow});
      await this.load(loaded.claim.id);
    } catch (error) {
      const failure = toApiError(error);
      this.breakError.set(await this.breakFailure(failure, loaded.claim));
      if (failure.problem && problemSlug(failure.problem) === 'confirmation-required') {
        this.needsConfirmation.set(true);
        // The box renders with the next change detection; focus it then.
        afterNextRender(() => this.breakDialog()?.focusConfirmation(), {injector: this.injector});
      }
    } finally {
      this.busy.set(false);
    }
  }

  private async breakFailure(failure: ApiError, claim: Claim): Promise<string | Said> {
    const first = holderFirst(claim);
    if (failure.unreachable) return 'baton did not answer, so the claim is still held. Try again in a moment.';
    if (failure.status === 403) return `Only maintainers of ${this.projectName()} and organization admins can break claims.`;
    // No problem detail: the status says what happened when it has one meaning (an empty 404 or 412).
    if (!failure.problem) return saidFor(failure, 'baton could not break the claim. Try again in a moment.', {project: this.projectName(), now: this.clock.now(), zone: this.zone});
    switch (problemSlug(failure.problem)) {
      case 'claim-no-longer-held':
        return `This claim ended before you broke it${await this.howItEnded(claim)}. Nothing was broken.`;
      case 'confirmation-required':
        return `${first}’s session became active. Check the box to break it anyway.`;
      case 'reason-required':
        return `Write at least 10 characters, so ${first} knows why.`;
      default:
        return said(problemSentence(failure.problem, {project: this.projectName(), now: this.clock.now(), zone: this.zone}), failure);
    }
  }

  /** ": Ana released it at 10:44" from the claim as it is now, or nothing when it cannot be read. */
  private async howItEnded(claim: Claim): Promise<string> {
    try {
      const now = await firstValueFrom(this.api.get('/v1/claims/{claimId}', {path: {claimId: claim.id}}));
      const at = now.ended_at ? ` at ${absoluteTime(new Date(now.ended_at), this.clock.now(), this.zone)}` : '';
      const first = holderFirst(now);
      switch (now.state) {
        case 'released':
          return `: ${first} released it${at}`;
        case 'expired':
          return `: its lease ran out${at}`;
        case 'broken':
          return `: someone broke it${at}`;
        case 'transferred':
          return `: it was handed over${at}`;
        default:
          return at ? `: it ended${at}` : '';
      }
    } catch {
      return '';
    }
  }

  protected async release(): Promise<void> {
    const loaded = this.loaded();
    if (!loaded?.claim.fencing_token) return;
    this.busy.set(true);
    this.actionError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/claims/{claimId}:release', {
          path: {claimId: loaded.claim.id},
          body: {fencing_token: loaded.claim.fencing_token},
          idempotencyKey: newIdempotencyKey(),
        }),
      );
      const holderNow = waiterHoldsNow(loaded.queue);
      this.toasts.show(`Released ${claimInSentence(loaded.claim)}.${holderNow ? ` ${holderNow}` : ''}`);
      this.changed.emit({claimId: loaded.claim.id, holderNow});
      await this.load(loaded.claim.id);
    } catch (error) {
      const failure = toApiError(error);
      this.actionError.set(
        failure.unreachable
          ? 'baton did not answer, so the claim is still held. Try again in a moment.'
          : saidFor(failure, 'baton could not release the claim. Try again in a moment.', {project: this.projectName(), now: this.clock.now(), zone: this.zone}),
      );
    } finally {
      this.busy.set(false);
    }
  }

  protected startAsk(): void {
    this.askText.set(this.askDefault());
    this.askError.set(null);
    this.askKey = newIdempotencyKey();
    this.asking.set(true);
  }

  protected async sendAsk(): Promise<void> {
    const loaded = this.loaded();
    const text = this.askText().trim();
    if (!loaded || !loaded.claim.holder.member) return;
    if (text.length < 1 || text.length > 2000) {
      this.askError.set('Write a message of 1 to 2,000 characters.');
      return;
    }
    this.busy.set(true);
    this.askError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/requests', {
          body: {kind: 'handoff', to_member: loaded.claim.holder.member.id, project: loaded.claim.project ?? undefined, subject: `claim:${loaded.claim.id}`, text},
          idempotencyKey: this.askKey,
        }),
      );
      this.asking.set(false);
      this.toasts.show(`Asked ${loaded.claim.holder.member.display_name} to hand over ${claimInSentence(loaded.claim)}.`);
    } catch (error) {
      const failure = toApiError(error);
      this.askError.set(
        failure.unreachable
          ? 'baton did not answer, so the request was not sent. Your text is kept; try again in a moment.'
          : saidFor(failure, 'baton could not send the request. Your text is kept; try again.', {project: this.projectName()}),
      );
    } finally {
      this.busy.set(false);
    }
  }

  protected holderName(claim: Claim): string {
    return claim.holder.member?.display_name ?? 'someone';
  }

  protected first(claim: Claim): string {
    return firstName(this.holderName(claim));
  }

  protected possessive(claim: Claim): string {
    return holderPossessive(claim);
  }

  protected waitedFor(claim: Claim): string {
    return claimPattern(claim);
  }
}
