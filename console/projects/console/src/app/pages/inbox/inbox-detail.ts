import {Component, ElementRef, Injector, afterNextRender, computed, effect, inject, input, output, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {
  agentName,
  AttributionLine,
  AuthoredTextBlock,
  Banner,
  BusyButton,
  FailureLine,
  ClaimBar,
  Clock,
  Command,
  READER_TIME_ZONE,
  ReasonDialog,
  type ReasonDialogResult,
  Time,
  Toasts,
  absoluteTime,
  agentOnDevice,
  chipFor,
  claimIsKey,
  claimInSentence,
  count,
  firstName,
  initiativeWord,
  teamName,
  possessive,
  problemSlug,
  saidFor,
  type AuthoredText,
  type Claim,
  type Decision,
  type Handoff,
  type InboxItem,
  type Project,
  type Request,
  type Result,
  type Run,
  type Said,
  type Session,
  type Step,
  type WorkItem,
  SessionPick,
  StepApproval,
  stepOfRun,
  Skeleton,
  acceptOutcome,
  acceptToast,
  claimTargets,
  declineLines,
  isCodingSession,
  sessionName,
  type AcceptFacts,
  type ClaimTarget,
} from 'baton-ui';
import {typeWord} from '../item/item-model';
import {shortDate} from '../work/work-model';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {isWaiting, lockTitle, releasedLine} from './inbox-model';
import {receiverName} from '../../sessions/end-words';
import {historyLink, inUseLink, settingsLink} from '../../core/routes';

/** What the detail shows: an inbox item and the record behind it, or a record the reader sent. */
export type InboxSelection = {readonly kind: 'item'; readonly item: InboxItem} | {readonly kind: 'sent-handoff'; readonly id: string} | {readonly kind: 'sent-request'; readonly id: string};

type Loaded =
  | {readonly kind: 'handoff'; readonly item: InboxItem | null; readonly handoff: Handoff; readonly mine: boolean; readonly sessions: readonly Session[]; readonly waiters: readonly Claim[]; readonly items: readonly string[]; readonly works: readonly (WorkItem | null)[]; readonly runs: readonly string[]; readonly senderLive: boolean; readonly maxHoldHours: number; readonly connectorLeaseMinutes: number}
  | {readonly kind: 'request'; readonly item: InboxItem | null; readonly request: Request; readonly mine: boolean; readonly claim: Claim | null; readonly askerSession: Session | null; readonly windowHours: number; readonly plan: {readonly id: string; readonly version: number | null} | null}
  | {readonly kind: 'take'; readonly item: InboxItem | null; readonly request: Request; readonly mine: boolean; readonly work: {readonly title: string; readonly link: readonly string[] | null}}
  | {readonly kind: 'decision'; readonly item: InboxItem; readonly decision: Decision}
  | {readonly kind: 'approval'; readonly item: InboxItem; readonly result: Result}
  | {readonly kind: 'step-approval'; readonly item: InboxItem | null; readonly request: Request | null; readonly run: Run; readonly step: Step; readonly results: readonly Result[]; readonly playbook: string | null}
  | {readonly kind: 'team'; readonly item: InboxItem; readonly work: WorkItem | null}
  | {readonly kind: 'lock'; readonly item: InboxItem; readonly work: WorkItem}
  | {readonly kind: 'notice'; readonly item: InboxItem};

const CONTEXT: {readonly key: keyof Handoff['context']; readonly label: string}[] = [
  {key: 'current_state', label: 'Current state'},
  {key: 'next_steps', label: 'Next steps'},
  {key: 'decisions', label: 'Decisions'},
  {key: 'open_questions', label: 'Open questions'},
  {key: 'gotchas', label: 'Gotchas'},
];

/** "plan:P-ii8hmdz02jjq@5" → the plan and its version. */
export function planSubject(subject: string | null | undefined): {id: string; version: number | null} | null {
  const match = /^plan:(P-[0-9a-z]+)(?:[@#]v?(\d+))?$/i.exec(subject ?? '');
  return match ? {id: match[1], version: match[2] ? Number(match[2]) : null} : null;
}

/**
 * One inbox item in detail, with what the reader can do about it (console.md, Inbox): accept or decline a handoff
 * with "Give the claims to", decide, approve a result against its checks, answer, decline or hand over for a request,
 * accept or decline a request to take work, take a team assignment, mark a notice done. After an answer to something
 * that waited, the page opens the next waiting item (D167).
 */
/** The record a selection names, whatever object carries it. */
function selectionKey(selection: InboxSelection): string {
  return selection.kind === 'item' ? `item:${selection.item.id}` : `${selection.kind}:${selection.id}`;
}

@Component({
  selector: 'bt-inbox-detail',
  imports: [AttributionLine, AuthoredTextBlock, Banner, BusyButton, ClaimBar, Command, FailureLine, ReasonDialog, RouterLink, SessionPick, Skeleton, StepApproval, Time],
  templateUrl: './inbox-detail.html',
  styleUrl: './inbox-detail.css',
})
export class InboxDetail {
  readonly selection = input.required<InboxSelection>();
  /** The list or the inbox count should read again: something was answered here. */
  readonly changed = output<void>();
  /** An item that waited for the reader was answered here, with the toast that says so: the page moves on (D167). */
  readonly answered = output<string>();

  private readonly api = inject(BatonApi);
  private readonly reader = inject(ConsoleSession);
  private readonly projects = inject(Projects);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly declineDialog = viewChild<ReasonDialog>('declineDialog');
  private readonly withdrawDialog = viewChild<ReasonDialog>('withdrawDialog');
  private readonly rejectDialog = viewChild<ReasonDialog>('rejectDialog');
  private readonly rejectStepDialog = viewChild<ReasonDialog>('rejectStepDialog');
  private readonly requestDeclineDialog = viewChild<ReasonDialog>('requestDeclineDialog');
  private readonly handOverDialog = viewChild<ReasonDialog>('handOverDialog');

  protected readonly loaded = signal<Loaded | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly busy = signal(false);
  /** The answer to a lock that ends while baton works on it: only its button works, and the other waits. */
  protected readonly lockAnswer = signal<'renew' | 'release' | null>(null);
  protected readonly actionError = signal<string | Said | null>(null);
  protected readonly dialogError = signal<string | Said | null>(null);
  protected readonly outcomeNotice = signal<string | null>(null);
  protected readonly target = signal<ClaimTarget | null>(null);
  protected readonly released = releasedLine;
  protected readonly chosenOption = signal<Decision['options'][number]['letter'] | null>(null);
  protected readonly evidence = signal<ReadonlySet<string>>(new Set());
  protected readonly answering = signal(false);
  protected readonly answerText = signal('');
  protected readonly carriedElsewhere = signal<string | null>(null);
  private actionKey = newIdempotencyKey();
  /** Renew and Let it go each keep their own key: trying one again repeats it, and the other is never taken for it. */
  private renewKey = newIdempotencyKey();
  private letGoKey = newIdempotencyKey();
  private acknowledged = new Set<string>();

  protected readonly readerId = computed(() => this.reader.me()?.member.id ?? null);
  /** While the handoff waits, its claims ride in it: "in a handoff to you until 02:00", not their session leases. */
  protected readonly carriedBy = (handoff: Handoff) => ((handoff.state === 'proposed' || handoff.state === 'acknowledged') ? {to: receiverName(handoff, this.readerId()), until: handoff.expires_at.at} : null);
  protected readonly contextSections = CONTEXT;
  protected readonly claimInSentence = claimInSentence;
  protected readonly claimIsKey = claimIsKey;
  protected readonly time = (at: string) => absoluteTime(new Date(at), this.clock.now(), this.zone);
  protected readonly chip = (kind: string, state: string | null | undefined) => chipFor(kind, state);
  protected readonly where = (session: Session) => sessionName(session);

  protected readonly project = computed<Project | null>(() => {
    const loaded = this.loaded();
    const id =
      loaded?.kind === 'handoff'
        ? loaded.handoff.project
        : loaded?.kind === 'request' || loaded?.kind === 'take'
          ? loaded.request.project
          : loaded?.kind === 'step-approval'
            ? (loaded.run.project ?? null)
            : loaded?.kind === 'team'
              ? (loaded.work?.project?.id ?? loaded.item.project?.id ?? null)
              : loaded?.kind === 'decision'
                ? (loaded.decision.project ?? null)
                : null;
    return id ? this.projects.byId(id) ?? null : null;
  });
  /**
   * The initiative a decision was asked in, by the name its inbox item carries (InboxItem.initiative names it for an
   * item about a record of an initiative); null for a decision of a run or a project.
   */
  protected readonly initiative = computed(() => {
    const loaded = this.loaded();
    if (loaded?.kind !== 'decision' || !loaded.decision.initiative) return null;
    const named = loaded.item.initiative;
    return named?.id === loaded.decision.initiative ? {name: named.name, word: initiativeWord(named.name)} : null;
  });
  protected readonly projectName = computed(() => this.project()?.name ?? 'the project');
  /** The project's History, where an input the approver wrote opens (D873). */
  protected readonly projectHistory = computed(() => (this.project()?.key ? historyLink(this.project()!.key) : null));

  protected readonly targets = computed(() => {
    const loaded = this.loaded();
    if (loaded?.kind !== 'handoff') return {choices: [] as ClaimTarget[], preselected: null as ClaimTarget | null};
    return claimTargets(loaded.sessions, loaded.handoff.sender.session?.id ?? null, loaded.handoff.claims);
  });
  private readonly acceptFacts = computed<AcceptFacts | null>(() => {
    const loaded = this.loaded();
    if (loaded?.kind !== 'handoff') return null;
    const hold = new Date(this.clock.now().getTime() + loaded.maxHoldHours * 3600_000);
    return {
      claims: loaded.handoff.claims,
      firstWaiters: loaded.waiters,
      items: loaded.items,
      runs: loaded.handoff.runs.length,
      project: this.projectName(),
      parkedUntil: absoluteTime(hold, this.clock.now(), this.zone),
      maxHoldHours: loaded.maxHoldHours,
      connectorLeaseMinutes: loaded.connectorLeaseMinutes,
    };
  });
  protected readonly parkedUntil = computed(() => this.acceptFacts()?.parkedUntil ?? '');
  protected readonly outcome = computed(() => {
    const facts = this.acceptFacts();
    const target = this.target();
    if (!facts) return '';
    if (target?.kind !== 'session' || isCodingSession(target.session)) return acceptOutcome(target, facts);
    const lastCall = new Date(target.session.last_seen_at).getTime();
    const after = (minutes: number) => this.time(new Date(lastCall + minutes * 60_000).toISOString());
    return acceptOutcome(target, facts, {code: after(10), other: after(facts.connectorLeaseMinutes)});
  });
  protected readonly noLiveSession = computed(() => this.loaded()?.kind === 'handoff' && this.targets().choices.every((choice) => choice.kind === 'next'));
  protected readonly handoffOpen = computed(() => {
    const loaded = this.loaded();
    return loaded?.kind === 'handoff' && (loaded.handoff.state === 'proposed' || loaded.handoff.state === 'acknowledged');
  });
  protected readonly declineConsequences = computed(() => {
    const loaded = this.loaded();
    if (loaded?.kind !== 'handoff') return [];
    return declineLines(loaded.handoff.sender.member?.display_name ?? 'the sender', loaded.senderLive, loaded.handoff.claims, loaded.waiters, loaded.items, loaded.handoff.runs.length);
  });
  protected readonly senderName = computed(() => {
    const loaded = this.loaded();
    return loaded?.kind === 'handoff' ? loaded.handoff.sender.member?.display_name ?? 'Someone' : '';
  });
  protected readonly receiverName = computed(() => {
    const loaded = this.loaded();
    if (loaded?.kind !== 'handoff') return '';
    const receiver = loaded.handoff.receiver;
    if (receiver.member) return receiver.member.id === this.readerId() ? 'you' : receiver.member.display_name;
    if (receiver.team) return `the ${receiver.team.name} team`;
    return 'its receiver';
  });
  protected readonly handOverConsequences = computed(() => {
    const loaded = this.loaded();
    if (loaded?.kind !== 'request' || !loaded.claim) return [];
    const asker = loaded.request.from.member?.display_name ?? 'The asker';
    const first = firstName(asker);
    const pattern = claimInSentence(loaded.claim);
    const holder = loaded.claim.holder;
    const where = holder.agent || holder.device ? agentOnDevice(holder.agent, holder.device) : null;
    const lines = [`${asker} gets ${pattern} when ${first} accepts.${where ? ` Your session, ${where}, keeps it until then.` : ''}`];
    const state = loaded.askerSession?.state;
    if (state === 'stale' || state === 'ended' || !loaded.askerSession) lines.push(`${possessive(first)} session is ${state === 'stale' ? 'stale' : 'not live'} now, so ${first} sees the handoff in the inbox and when the next session starts.`);
    else lines.push(`${possessive(first)} session is ${state} now, so its agent hears of the handoff at its next call.`);
    const until = new Date(this.clock.now().getTime() + loaded.windowHours * 3600_000);
    lines.push(`If ${first} does not accept by ${this.time(until.toISOString())} (${count(loaded.windowHours, 'hour')}), the claim comes back to your session if it is live; otherwise it is released.`);
    return lines;
  });

  constructor() {
    effect(() => {
      const selection = this.selection();
      untracked(() => {
        // The list hands over a new selection object for the same record whenever it reloads (after a live event,
        // for one): read it again quietly, so an open dialog and what the reader chose stay as they are.
        const key = selectionKey(selection);
        if (key === this.shownKey && this.loaded()) {
          void this.load(selection, true);
          return;
        }
        this.shownKey = key;
        this.loaded.set(null);
        this.failure.set(null);
        this.actionError.set(null);
        this.outcomeNotice.set(null);
        this.answering.set(false);
        this.carriedElsewhere.set(null);
        void this.load(selection);
      });
    });
  }

  private shownKey: string | null = null;

  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  /** The one heading of the open item, which the sheet's header shows (console.md, Inbox): never the kind twice. */
  readonly title = computed((): string | null => {
    const loaded = this.loaded();
    if (!loaded) return null;
    switch (loaded.kind) {
      case 'handoff':
        return loaded.mine ? `Handoff from ${this.senderName()}` : `Your handoff to ${this.receiverName()}`;
      case 'request': {
        const asker = loaded.request.from.member?.display_name ?? 'Someone';
        if (loaded.plan) return `Approve ${loaded.plan.version ? `version ${loaded.plan.version} of ` : ''}${loaded.plan.id}?`;
        if (loaded.claim) return `${loaded.mine ? `${asker} asks for` : 'You asked for'} ${claimInSentence(loaded.claim)}`;
        if (loaded.mine) return loaded.request.kind === 'review' ? 'Review for you' : 'Question for you';
        return `Your request to ${loaded.request.to.member?.display_name ?? loaded.request.to.team?.name ?? 'someone'}`;
      }
      case 'take':
        return loaded.mine ? `${loaded.request.from.member?.display_name ?? 'Someone'} asks to take ${loaded.work.title}` : `You asked to take ${loaded.work.title}`;
      case 'decision':
        return 'Decision for you';
      case 'approval':
        return `Approve ${this.resultName(loaded.result)}?`;
      case 'step-approval':
        return `Approve ${stepOfRun(loaded.step, loaded.run)}?`;
      case 'team':
        return loaded.item.kind === 'team_assignment' ? 'Team assignment' : 'Delegated item';
      case 'lock':
        return lockTitle(loaded.work.title, loaded.item.ends_at, this.clock.now(), this.zone);
      case 'notice':
        return this.noticeTitle(loaded.item);
    }
  });
  /** The state chips beside the title: the record's state, and a result's source. */
  readonly titleChips = computed((): readonly {readonly group: string; readonly state: string; readonly label?: string}[] => {
    const loaded = this.loaded();
    if (!loaded) return [];
    const chip = (kind: string, state: string | null | undefined) => {
      const found = chipFor(kind, state);
      return found ? [{group: found.group, state: found.state}] : [];
    };
    switch (loaded.kind) {
      case 'handoff':
        return chip('handoff', loaded.handoff.state);
      case 'request':
      case 'take':
        return chip('request', loaded.request.state);
      case 'decision':
        return loaded.decision.state === 'open' ? [{group: 'requests', state: 'open'}] : [{group: 'requests', state: 'answered', label: loaded.decision.state === 'taken' ? 'Decided' : 'Withdrawn'}];
      case 'approval':
        return [...chip('result', loaded.result.state), {group: 'sources', state: loaded.result.unattributed ? 'unattributed' : loaded.result.source}];
      case 'step-approval':
        return [{group: 'steps', state: loaded.step.state}];
      default:
        return [];
    }
  });

  /**
   * Why a step no longer waits for this approval (run-view.md, the inbox's step approval): the reader approved it
   * from a chat, or another approval closed it, with when.
   */
  protected readonly noLongerWaits = computed(() => {
    const loaded = this.loaded();
    if (loaded?.kind !== 'step-approval') return null;
    const step = loaded.step;
    const head = `Step ${step.number} no longer waits for this approval`;
    const closing = [...(step.approvals ?? [])].reverse().find((one) => one.verdict === 'approved');
    if (!closing) return `${head}.`;
    const at = this.time(closing.created_at);
    if (closing.approver.member?.id === this.readerId()) {
      const chat = closing.approver.trust === 'mcp_connector' ? ` from your ${agentName(closing.approver.agent).replace(/ (Cowork|in claude\.ai)$/, '')} chat` : '';
      return `You approved step ${step.number}${chat} at ${at}.`;
    }
    return `${head}: it closed with another approval at ${at}.`;
  });

  /** The heading should take focus once the record the detail shows next has loaded. */
  private focusPending = false;

  /**
   * Focuses the detail's heading, as opening an item from the list does: after the next render when the record is
   * there, otherwise as soon as it loads, so moving to another item focuses that item's heading, never the old one.
   */
  focusHeading(): void {
    this.focusPending = true;
    afterNextRender(() => this.flushFocus(), {injector: this.injector});
  }

  private flushFocus(): void {
    // The item's heading is its sheet's title.
    const heading = this.host.nativeElement.closest('dialog')?.querySelector<HTMLElement>('.sheet-head h2');
    if (!this.focusPending || !heading || !this.loaded()) return;
    this.focusPending = false;
    heading.focus();
  }

  protected async load(selection: InboxSelection, quiet = false): Promise<void> {
    try {
      const loaded = await this.read(selection);
      if (this.selection() !== selection) return;
      this.loaded.set(loaded);
      if (this.focusPending) afterNextRender(() => this.flushFocus(), {injector: this.injector});
      if (!quiet) {
        this.actionKey = newIdempotencyKey();
        this.renewKey = newIdempotencyKey();
        this.letGoKey = newIdempotencyKey();
        if (loaded.kind === 'handoff') this.target.set(this.targets().preselected);
        if (loaded.kind === 'decision') this.chosenOption.set(loaded.decision.recommended);
        if (loaded.kind === 'approval') this.evidence.set(new Set((loaded.result.checks ?? []).map((check) => check.id)));
      }
      if (loaded.kind === 'handoff' && loaded.mine && loaded.handoff.state === 'proposed' && !this.acknowledged.has(loaded.handoff.id)) {
        this.acknowledged.add(loaded.handoff.id);
        void this.acknowledge(loaded.handoff.id);
      }
    } catch (error) {
      if (this.selection() === selection) this.failure.set(toApiError(error));
    }
  }

  private async read(selection: InboxSelection): Promise<Loaded> {
    if (selection.kind === 'sent-handoff') return this.readHandoff(selection.id, null);
    if (selection.kind === 'sent-request') return this.readRequest(selection.id, null);
    const item = selection.item;
    switch (item.kind) {
      case 'handoff':
        return this.readHandoff(item.ref, item);
      case 'request':
        return this.readRequest(item.ref, item);
      case 'decision':
        return {kind: 'decision', item, decision: await firstValueFrom(this.api.get('/v1/decisions/{decisionId}', {path: {decisionId: item.ref}}))};
      case 'approval':
        // A run step's approval names its step (ref step:<stp_>), never a result (D115); a result's, the result
        // (res_); an approval of anything else, such as a plan's version, names the request it answers (req_).
        if (item.ref.startsWith('step:')) return this.readStepApproval(item.ref, item, null);
        if (item.ref.startsWith('req_')) return this.readRequest(item.ref, item);
        return {kind: 'approval', item, result: await firstValueFrom(this.api.get('/v1/results/{resultId}', {path: {resultId: item.ref}}))};
      case 'team_assignment':
      case 'delegated_item': {
        const work = await firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId: item.ref}})).catch(() => null);
        return {kind: 'team', item, work};
      }
      case 'lock_expiring': {
        // Without the item there is nothing to renew or let go: the plain notice, with Mark done.
        const work = await firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId: item.ref}})).catch(() => null);
        return work ? {kind: 'lock', item, work} : {kind: 'notice', item};
      }
      default:
        return {kind: 'notice', item};
    }
  }

  private async readHandoff(id: string, item: InboxItem | null): Promise<Loaded> {
    const handoff = await firstValueFrom(this.api.get('/v1/handoffs/{handoffId}', {path: {handoffId: id}}));
    const mine = handoff.receiver.member?.id === this.readerId() || (!!handoff.receiver.team && handoff.sender.member?.id !== this.readerId());
    const [sessions, waiters, works, sender, policy] = await Promise.all([
      mine && handoff.project
        ? firstValueFrom(this.api.get('/v1/sessions', {query: {project: handoff.project, member: 'me', live: true, limit: 50}}))
            .then((page) => page.items)
            .catch(() => [] as Session[])
        : Promise.resolve([] as Session[]),
      Promise.all(
        handoff.claims
          .filter((claim) => claim.queue_length > 0)
          .map((claim) =>
            firstValueFrom(this.api.get('/v1/claims/{claimId}/queue', {path: {claimId: claim.id}}))
              .then((queue) => queue[0] ?? null)
              .catch(() => null),
          ),
      ).then((found) => found.filter((one): one is Claim => !!one)),
      Promise.all(handoff.items.map((itemId) => firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId}})).catch(() => null))),
      handoff.sender.session
        ? firstValueFrom(this.api.get('/v1/sessions/{sessionId}', {path: {sessionId: handoff.sender.session.id}}))
            .then((session) => ({live: session.state !== 'ended', run: session.run ?? null}))
            .catch(() => ({live: false, run: null}))
        : Promise.resolve({live: false, run: null}),
      handoff.project
        ? firstValueFrom(this.api.get('/v1/projects/{projectId}/policy', {path: {projectId: handoff.project}})).catch(() => null)
        : Promise.resolve(null),
    ]);
    // Its work by title, or by id where the reader cannot read it.
    const items = works.map((work, index) => work?.title ?? handoff.items[index]);
    // A run is named by its goal when the sender's session runs it ("Refunds split"), else by its id; the session's
    // headline is the run's progress line, never its name (D997).
    const runs = handoff.runs.map((runId) => (sender.run?.id === runId ? (sender.run.goal ?? runId) : runId));
    return {kind: 'handoff', item, handoff, mine, sessions, waiters, items, works, runs, senderLive: sender.live, maxHoldHours: Math.round((policy?.effective.max_hold_minutes ?? 480) / 60), connectorLeaseMinutes: policy?.effective.connector_claim_lease_minutes ?? 60};
  }

  private async readRequest(id: string, item: InboxItem | null): Promise<Loaded> {
    const request = await firstValueFrom(this.api.get('/v1/requests/{requestId}', {path: {requestId: id}}));
    const mine = request.from.member?.id !== this.readerId();
    if (request.kind === 'take') return {kind: 'take', item, request, mine, work: await this.workOf(request, item)};
    if (request.kind === 'approval' && request.subject?.startsWith('step:')) return this.readStepApproval(request.subject, item, request);
    const claimId = request.kind === 'handoff' && request.subject?.startsWith('claim:') ? request.subject.slice('claim:'.length) : null;
    const [claim, askerSession, policy] = await Promise.all([
      claimId ? firstValueFrom(this.api.get('/v1/claims/{claimId}', {path: {claimId}})).catch(() => null) : Promise.resolve(null),
      request.from.session
        ? firstValueFrom(this.api.get('/v1/sessions/{sessionId}', {path: {sessionId: request.from.session.id}})).catch(() => null)
        : Promise.resolve(null),
      request.project ? firstValueFrom(this.api.get('/v1/projects/{projectId}/policy', {path: {projectId: request.project}})).catch(() => null) : Promise.resolve(null),
    ]);
    return {kind: 'request', item, request, mine, claim, askerSession, windowHours: policy?.effective.handoff_window_hours ?? 16, plan: request.kind === 'approval' ? planSubject(request.subject) : null};
  }

  /**
   * A run step's approval (docs/design/run-view.md, AC-276): the open request; the run read now, for the step and its
   * marks, which are computed when read (R44.4); the step's results with their checks, the evidence to approve against.
   */
  private async readStepApproval(subject: string, item: InboxItem | null, known: Request | null): Promise<Loaded> {
    const stepId = subject.slice('step:'.length);
    let request = known;
    if (!request && item?.project) {
      const open = await firstValueFrom(this.api.get('/v1/requests', {query: {direction: 'received', state: 'open', project: item.project.id, limit: 100}})).catch(() => null);
      request = open?.items.find((one) => one.subject === subject) ?? null;
    }
    // getRequest carries what the addressee wrote of the step's inputs, which a list omits (D78); the listed request
    // still answers when it cannot be read whole.
    if (request && !request.approver_inputs) {
      const listed: Request = request;
      request = await firstValueFrom(this.api.get('/v1/requests/{requestId}', {path: {requestId: listed.id}})).catch(() => listed);
    }
    const runId =
      request?.run ??
      (await firstValueFrom(this.api.get('/v1/runs', {query: {step: stepId, limit: 1}}))
        .then((page) => page.items[0]?.id ?? null)
        .catch(() => null));
    if (!runId) throw new ApiError(404, null, null);
    const run = await firstValueFrom(this.api.get('/v1/runs/{runId}', {path: {runId}}));
    const step = run.steps.find((one) => one.id === stepId);
    if (!step) throw new ApiError(404, null, null);
    const [results, playbooks] = await Promise.all([
      Promise.all((step.results ?? []).map((resultId) => firstValueFrom(this.api.get('/v1/results/{resultId}', {path: {resultId}})).catch(() => null))).then((found) => found.filter((one): one is Result => !!one)),
      run.playbook ? firstValueFrom(this.api.get('/v1/playbooks', {query: {limit: 200}})).catch(() => null) : Promise.resolve(null),
    ]);
    const pinned = playbooks?.items.find((one) => one.ref === run.playbook);
    return {kind: 'step-approval', item, request, run, step, results, playbook: pinned ? `${pinned.title}, version ${pinned.version}` : null};
  }

  /** The work a take request asks for: an item by its title, a step by the inbox's words ("Asked to take …"). */
  private async workOf(request: Request, item: InboxItem | null): Promise<{title: string; link: readonly string[] | null}> {
    const unit = request.take?.unit ?? request.subject ?? '';
    const named = item?.summary.replace(/^(?:Asked to take|\S+ asks to take)\s+/, '') || null;
    if (unit.startsWith('item:')) {
      const itemId = unit.slice('item:'.length);
      const title = await firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId}}))
        .then((found) => found.title)
        .catch(() => named ?? itemId);
      return {title, link: ['/items', itemId]};
    }
    return {title: named ?? 'this step', link: null};
  }

  private async acknowledge(handoffId: string): Promise<void> {
    try {
      await firstValueFrom(this.api.post('/v1/handoffs/{handoffId}:acknowledge', {path: {handoffId}, idempotencyKey: newIdempotencyKey()}));
      await this.load(this.selection(), true);
    } catch {
      // Seen is a courtesy to the sender; the detail works without it.
    }
  }

  private sentence(failure: ApiError, fallback: string): string | Said {
    if (failure.unreachable) return fallback;
    return saidFor(failure, fallback, {project: this.projectName(), organization: this.reader.me()?.organization.name, now: this.clock.now(), zone: this.zone});
  }

  /**
   * After an action succeeded: an item that waited for the reader is answered, so the page shows the toast and opens
   * the next waiting item (D167); anything else stays open here, read again.
   */
  private async done(toast: string): Promise<void> {
    const selection = this.selection();
    if (selection.kind === 'item' && isWaiting(selection.item)) {
      this.answered.emit(toast);
      return;
    }
    this.toasts.show(toast);
    this.changed.emit();
    await this.load(selection, true);
  }

  private async act(run: () => Promise<unknown>, toast: string | (() => string), fallback: string, onError?: (failure: ApiError) => string | null): Promise<boolean> {
    this.busy.set(true);
    this.actionError.set(null);
    try {
      await run();
      this.actionKey = newIdempotencyKey();
      await this.done(typeof toast === 'string' ? toast : toast());
      return true;
    } catch (error) {
      const failure = toApiError(error);
      this.actionError.set(onError?.(failure) ?? this.sentence(failure, fallback));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  protected async accept(): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'handoff') return;
    const target = this.target();
    const session = target?.kind === 'session' ? target.session : null;
    let parkedUntil: string | null = null;
    await this.act(
      async () => {
        const accepted = await firstValueFrom(
          this.api.post('/v1/handoffs/{handoffId}:accept', {path: {handoffId: loaded.handoff.id}, body: session ? {session: session.id} : {}, idempotencyKey: this.actionKey}),
        );
        parkedUntil = accepted.claims_parked_until ? this.time(accepted.claims_parked_until) : null;
      },
      () => acceptToast(target, loaded.handoff.claims, this.projectName(), parkedUntil),
      'baton did not answer, so the handoff is still waiting. Try again in a moment.',
      (failure) => {
        const slug = failure.problem ? problemSlug(failure.problem) : null;
        if (slug === 'session-not-eligible' && session) {
          void this.load(this.selection(), true).then(() => this.target.set(this.targets().preselected));
          return `${sessionName(session)} ended before you accepted. Nothing changed; choose where the claims go again.`;
        }
        if (slug === 'already-accepted') {
          const by = failure.problem?.holder?.member?.display_name;
          return by ? `${by} accepted it already.` : 'Someone accepted it already.';
        }
        return null;
      },
    );
  }

  protected openDecline(): void {
    this.dialogError.set(null);
    this.actionKey = newIdempotencyKey();
    this.declineDialog()?.open();
  }

  protected async decline(result: ReasonDialogResult): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'handoff') return;
    this.busy.set(true);
    this.dialogError.set(null);
    try {
      await firstValueFrom(this.api.post('/v1/handoffs/{handoffId}:decline', {path: {handoffId: loaded.handoff.id}, body: {reason: result.reason}, idempotencyKey: this.actionKey}));
      this.declineDialog()?.close();
      await this.done(loaded.senderLive ? `Declined. The claims went back to ${possessive(this.senderName())} session.` : 'Declined. The claims were released.');
    } catch (error) {
      this.dialogError.set(this.sentence(toApiError(error), 'baton did not answer, so the handoff is still waiting. Try again in a moment.'));
    } finally {
      this.busy.set(false);
    }
  }

  protected openWithdraw(): void {
    this.dialogError.set(null);
    this.actionKey = newIdempotencyKey();
    this.withdrawDialog()?.open();
  }

  protected async withdraw(): Promise<void> {
    const loaded = this.loaded();
    if (!loaded) return;
    this.busy.set(true);
    this.dialogError.set(null);
    try {
      if (loaded.kind === 'handoff') {
        await firstValueFrom(this.api.post('/v1/handoffs/{handoffId}:withdraw', {path: {handoffId: loaded.handoff.id}, body: {}, idempotencyKey: this.actionKey}));
        this.toasts.show('Withdrawn. The claims came back to your session if it is live.');
      } else if (loaded.kind === 'request' || loaded.kind === 'take') {
        await firstValueFrom(this.api.post('/v1/requests/{requestId}:withdraw', {path: {requestId: loaded.request.id}, body: {}, idempotencyKey: this.actionKey}));
        this.toasts.show('Withdrawn. The request is closed.');
      }
      this.withdrawDialog()?.close();
      this.changed.emit();
      await this.load(this.selection(), true);
    } catch (error) {
      this.dialogError.set(this.sentence(toApiError(error), 'baton could not withdraw it. Try again in a moment.'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async decide(): Promise<void> {
    const loaded = this.loaded();
    const chosen = this.chosenOption();
    if (loaded?.kind !== 'decision' || !chosen) return;
    const asker = loaded.decision.question.author?.display_name;
    await this.act(
      () => firstValueFrom(this.api.post('/v1/decisions/{decisionId}:decide', {path: {decisionId: loaded.decision.id}, body: {chosen}, ifMatch: loaded.decision.version, idempotencyKey: this.actionKey})),
      `Decided: ${chosen}.${asker && loaded.decision.run ? ` ${possessive(asker)} run continues.` : ''}`,
      'baton did not answer, so nothing was decided. Try again in a moment.',
      (failure) => {
        // A decision of an initiative refuses a reader who views every one of its projects (403 forbidden): no
        // project to name, so the sheet names the initiative and how to get a role in it.
        const initiative = this.initiative();
        if (!initiative || !failure.problem || problemSlug(failure.problem) !== 'forbidden') return null;
        return `You view the projects of the ${initiative.name}${initiative.word}, so you cannot decide this. A maintainer of one of them can give you a contributor role.`;
      },
    );
  }

  protected toggleEvidence(id: string, checked: boolean): void {
    const next = new Set(this.evidence());
    if (checked) next.add(id);
    else next.delete(id);
    this.evidence.set(next);
  }

  protected resultName(result: Result): string {
    const kinds: Record<Result['kind'], string> = {
      commit: 'commit',
      pull_request: 'pull request',
      ci_run: 'CI run',
      release_tag: 'release',
      deployment: 'deployment',
      document_version: 'document version',
      file: 'file',
      test_report: 'test report',
      dataset_version: 'dataset version',
      analysis: 'analysis',
      finding: 'finding',
      decision: 'decision',
      report: 'report',
      deck: 'deck',
    };
    const key = result.kind === 'commit' ? (result.details.sha ?? result.natural_key).slice(0, 7) : result.natural_key;
    return `${kinds[result.kind]} ${key}`;
  }

  protected async approve(): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'approval') return;
    const evidence = [...this.evidence()];
    await this.act(
      () => firstValueFrom(this.api.post('/v1/results/{resultId}:approve', {path: {resultId: loaded.result.id}, body: {evidence, covers_version: loaded.result.version}, idempotencyKey: this.actionKey})),
      `Approved ${this.resultName(loaded.result)} against ${count(evidence.length, 'check')}.`,
      'baton did not answer, so nothing was approved. Try again in a moment.',
      (failure) => (failure.problem && problemSlug(failure.problem) === 'self-approval' ? 'You cannot approve work done on your own behalf. Ask another maintainer.' : null),
    );
  }

  /** "step 8 of EU fee benchmarks". */
  protected readonly stepOfRun = stepOfRun;

  protected async approveStep(evidence: readonly string[]): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'step-approval' || !loaded.request) return;
    const request = loaded.request;
    await this.act(
      () => firstValueFrom(this.api.post('/v1/requests/{requestId}:answer', {path: {requestId: request.id}, body: {approve: true, evidence: [...evidence]}, idempotencyKey: this.actionKey})),
      `Approved ${stepOfRun(loaded.step, loaded.run)}.`,
      'baton did not answer, so nothing was approved. Try again in a moment.',
      (failure) => this.stepRefusal(failure, loaded),
    );
  }

  protected openStepReject(): void {
    this.dialogError.set(null);
    this.actionKey = newIdempotencyKey();
    this.rejectStepDialog()?.open();
  }

  protected async rejectStep(result: ReasonDialogResult): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'step-approval' || !loaded.request) return;
    this.busy.set(true);
    this.dialogError.set(null);
    try {
      await firstValueFrom(this.api.post('/v1/requests/{requestId}:answer', {path: {requestId: loaded.request.id}, body: {approve: false, text: result.reason}, idempotencyKey: this.actionKey}));
      this.rejectStepDialog()?.close();
      await this.done(`Rejected ${stepOfRun(loaded.step, loaded.run)}. It closes as Changes requested.`);
    } catch (error) {
      const failure = toApiError(error);
      this.dialogError.set(this.stepRefusal(failure, loaded) ?? this.sentence(failure, 'baton could not record the rejection. Try again in a moment.'));
    } finally {
      this.busy.set(false);
    }
  }

  /** The refusals of a step approval, in the step's words. */
  private stepRefusal(failure: ApiError, loaded: Extract<Loaded, {kind: 'step-approval'}>): string | null {
    const slug = failure.problem ? problemSlug(failure.problem) : null;
    if (slug === 'self-approval') return `You wrote what this step approves, so you cannot approve it. Ask another maintainer of ${this.projectName()}.`;
    if (slug === 'transition-not-allowed') return `Step ${loaded.step.number} no longer waits for this approval. Nothing changed.`;
    return null;
  }

  protected openReject(): void {
    this.dialogError.set(null);
    this.actionKey = newIdempotencyKey();
    this.rejectDialog()?.open();
  }

  protected async reject(result: ReasonDialogResult): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'approval') return;
    this.busy.set(true);
    this.dialogError.set(null);
    try {
      await firstValueFrom(this.api.post('/v1/results/{resultId}:reject', {path: {resultId: loaded.result.id}, body: {reason: result.reason, covers_version: loaded.result.version}, idempotencyKey: this.actionKey}));
      this.rejectDialog()?.close();
      await this.done(`Rejected ${this.resultName(loaded.result)}.`);
    } catch (error) {
      const failure = toApiError(error);
      this.dialogError.set(failure.problem && problemSlug(failure.problem) === 'self-approval' ? 'You cannot approve work done on your own behalf. Ask another maintainer.' : this.sentence(failure, 'baton could not record the rejection. Try again in a moment.'));
    } finally {
      this.busy.set(false);
    }
  }

  protected startAnswer(): void {
    this.answerText.set('');
    this.actionError.set(null);
    this.actionKey = newIdempotencyKey();
    this.answering.set(true);
  }

  protected async sendAnswer(): Promise<void> {
    const loaded = this.loaded();
    const text = this.answerText().trim();
    if (loaded?.kind !== 'request') return;
    if (!text || text.length > 2000) {
      this.actionError.set('Write an answer of 1 to 2,000 characters.');
      return;
    }
    const asker = loaded.request.from.member?.display_name ?? 'the asker';
    const done = await this.act(
      () => firstValueFrom(this.api.post('/v1/requests/{requestId}:answer', {path: {requestId: loaded.request.id}, body: {text}, idempotencyKey: this.actionKey})),
      `Answered ${asker}.`,
      'baton did not answer, so your answer was not sent. Your text is kept; try again in a moment.',
    );
    if (done) this.answering.set(false);
  }

  protected openRequestDecline(): void {
    this.dialogError.set(null);
    this.actionKey = newIdempotencyKey();
    this.requestDeclineDialog()?.open();
  }

  protected async declineRequest(result: ReasonDialogResult): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'request' && loaded?.kind !== 'take') return;
    this.busy.set(true);
    this.dialogError.set(null);
    try {
      await firstValueFrom(this.api.post('/v1/requests/{requestId}:decline', {path: {requestId: loaded.request.id}, body: {reason: result.reason}, idempotencyKey: this.actionKey}));
      this.requestDeclineDialog()?.close();
      await this.done(`Declined. ${loaded.request.from.member?.display_name ?? 'The asker'} sees your reason in the inbox.`);
    } catch (error) {
      this.dialogError.set(this.sentence(toApiError(error), 'baton could not decline the request. Try again in a moment.'));
    } finally {
      this.busy.set(false);
    }
  }

  protected openHandOver(): void {
    this.dialogError.set(null);
    this.carriedElsewhere.set(null);
    this.actionKey = newIdempotencyKey();
    this.handOverDialog()?.open();
  }

  protected async handOver(result: ReasonDialogResult): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'request' || !loaded.claim || !loaded.request.from.member) return;
    const claim = loaded.claim;
    this.busy.set(true);
    this.dialogError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/handoffs', {
          body: {
            receiver: {kind: 'member', member: loaded.request.from.member.id},
            project: loaded.request.project ?? undefined,
            claims: claim.fencing_token ? [{claim: claim.id, fencing_token: claim.fencing_token}] : [],
            context: result.reason ? {current_state: result.reason} : {},
            // No sending session: baton refuses a console that names its member's session (404), and the claims
            // say where the work comes from.
          },
          idempotencyKey: this.actionKey,
        }),
      );
      this.handOverDialog()?.close();
      const asker = loaded.request.from.member.display_name;
      await this.done(`Handed over. ${asker} gets ${claimInSentence(claim)} when ${firstName(asker)} accepts.`);
    } catch (error) {
      const failure = toApiError(error);
      if (failure.problem && problemSlug(failure.problem) === 'carried-elsewhere') {
        this.carriedElsewhere.set(claim.carried_by ?? null);
        this.dialogError.set('This claim is already in another handoff of yours. Withdraw that one first.');
      } else {
        this.dialogError.set(this.sentence(failure, 'baton did not answer, so nothing was handed over. Try again in a moment.'));
      }
    } finally {
      this.busy.set(false);
    }
  }

  /** Accepts a request to take work: the asker becomes responsible, with the request as the reason (R56.4). */
  protected async acceptTake(): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'take') return;
    const asker = loaded.request.from.member?.display_name ?? 'The asker';
    await this.act(
      () => firstValueFrom(this.api.post('/v1/requests/{requestId}:answer', {path: {requestId: loaded.request.id}, body: {accept: true}, idempotencyKey: this.actionKey})),
      `Accepted. ${asker} is responsible for ${loaded.work.title}; ${firstName(asker)} is told, with the request as the reason.`,
      'baton did not answer, so the request is still open. Try again in a moment.',
    );
  }

  /** Who decides a take request, and why the reader: "You own its plan". */
  protected deciderWords(request: Request): string {
    switch (request.take?.decider_basis) {
      case 'accountable':
        return 'You are its accountable';
      case 'maintainer':
        return `You maintain ${this.projectName()}`;
      default:
        return 'You own its plan';
    }
  }

  /** "4 of 5 open, 5 after this". */
  protected loadWords(request: Request): string | null {
    const load = request.take?.requester_load;
    return load ? `${load.open} of ${load.capacity} open, ${load.open + 1} after this` : null;
  }

  protected async take(): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'team') return;
    await this.act(
      () => firstValueFrom(this.api.post('/v1/inbox/{inboxItemId}:take', {path: {inboxItemId: loaded.item.id}, body: {}, idempotencyKey: this.actionKey})),
      `You took ${loaded.work?.title ?? 'the item'}; the others see it as taken.`,
      'baton did not answer, so it is not taken yet. Try again in a moment.',
    );
  }

  /**
   * Why the lock ends and what happens otherwise (console.md, Inbox, a lock that ends): how long nothing of the
   * reader's touched the item, and when it goes back to Ready.
   */
  protected lockWhy(loaded: Extract<Loaded, {kind: 'lock'}>): string {
    const since = loaded.work.lock?.last_renewed_at;
    const hours = since ? Math.max(1, Math.round((this.clock.now().getTime() - new Date(since).getTime()) / 3_600_000)) : null;
    const ends = loaded.item.ends_at ? ` at ${this.time(loaded.item.ends_at)}` : '';
    return `${hours ? `Nothing of yours touched it for ${count(hours, 'hour')}. ` : ''}Renew it to keep it yours; otherwise it goes back to Ready${ends} and someone else can start it.`;
  }

  protected async renew(): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'lock') return;
    let until: string | null = null;
    this.lockAnswer.set('renew');
    await this.act(
      async () => {
        const renewed = await firstValueFrom(this.api.post('/v1/items/{itemId}/lock:renew', {path: {itemId: loaded.work.id}, idempotencyKey: this.renewKey}));
        until = renewed.lock?.lease_end.at ?? null;
      },
      () => `Renewed. ${loaded.work.title} stays yours${until ? ` until ${this.time(until)}` : ''}.`,
      'baton did not answer, so the lock is not renewed yet. Try again in a moment.',
    ).finally(() => this.lockAnswer.set(null));
  }

  /** Let it go: the item goes back to Ready now, and the warning, which a release does not close, is done. */
  protected async letGo(): Promise<void> {
    const loaded = this.loaded();
    if (loaded?.kind !== 'lock') return;
    this.lockAnswer.set('release');
    await this.act(
      async () => {
        await firstValueFrom(this.api.post('/v1/items/{itemId}/transitions', {path: {itemId: loaded.work.id}, body: {event: 'release'}, idempotencyKey: this.letGoKey}));
        await firstValueFrom(this.api.post('/v1/inbox/{inboxItemId}:done', {path: {inboxItemId: loaded.item.id}, idempotencyKey: newIdempotencyKey()})).catch(() => undefined);
      },
      `Let go. ${loaded.work.title} is back in Ready for anyone to start.`,
      'baton did not answer, so the lock is still yours. Try again in a moment.',
    ).finally(() => this.lockAnswer.set(null));
  }

  protected async markDone(): Promise<void> {
    const loaded = this.loaded();
    if (!loaded || !('item' in loaded) || !loaded.item) return;
    const item = loaded.item;
    await this.act(
      () => firstValueFrom(this.api.post('/v1/inbox/{inboxItemId}:done', {path: {inboxItemId: item.id}, idempotencyKey: this.actionKey})),
      'Marked done.',
      'baton did not answer, so it is not marked done. Try again in a moment.',
    );
  }

  /** The handoff's context sections that have text, in the order the design lists them. */
  protected sections(handoff: Handoff): {label: string; text: AuthoredText}[] {
    return CONTEXT.map((section) => ({label: section.label, text: handoff.context[section.key] ?? null})).filter((one): one is {label: string; text: AuthoredText} => !!one.text);
  }

  /**
   * What the reader can do about a notice: open where it points. The link is the sheet's primary button when the
   * reader's next step is at its other end: a handoff's notice (AC-391, AC-405), and a notice baton keeps until its
   * work is done (lessons to confirm, a placeholder to merge). Every other link is quiet. The inbox page has no
   * primary of its own (DESIGN.md, Side sheet; console.md, Which notice link leads).
   */
  protected noticeLink(item: InboxItem): {link: readonly string[]; fragment?: string; query?: Record<string, string>; label: string; primary?: boolean} | null {
    const key = item.project?.key;
    switch (item.kind) {
      case 'mention': {
        const [itemId, fragment] = item.ref.split('#');
        return itemId.startsWith('T-') ? {link: ['/items', itemId], fragment, label: 'Open the item'} : null;
      }
      case 'break':
      case 'contention':
        return key ? {link: inUseLink(key), label: 'Open In use'} : null;
      case 'notice':
        // An import placeholder to merge: its row in People, where Merge… is (admins only).
        if (item.ref.startsWith('placeholder:')) return {link: ['/org/people'], query: {placeholder: item.ref.slice('placeholder:'.length)}, label: 'Open it in People', primary: true};
        // Claims a pending handoff carried were released (a device revoked as lost, a token revoked): its sheet, here in the inbox.
        if (item.ref.startsWith('hof_')) return {link: ['/inbox', item.ref], label: 'Open the handoff', primary: true};
        return key && item.ref.startsWith('lessons') ? {link: settingsLink(key, 'lessons'), label: 'Open Agent lessons', primary: true} : null;
      default:
        return null;
    }
  }

  protected planCommand(plan: {id: string; version: number | null}): string {
    return plan.version ? `baton plan approve ${plan.id} --version ${plan.version}` : `baton plan approve ${plan.id}`;
  }

  protected readonly firstName = firstName;
  protected readonly typeWord = typeWord;
  protected readonly shortDate = shortDate;
  protected readonly teamName = teamName;
  protected readonly possessiveName = possessive;

  protected holderWhere(claim: Claim): string {
    return agentOnDevice(claim.holder.agent, claim.holder.device);
  }

  /** A notice's title: "Ben Okafor mentioned you", "Your claim was broken". */
  protected noticeTitle(item: InboxItem): string {
    switch (item.kind) {
      case 'mention':
        return 'You were mentioned';
      case 'break':
        return 'A claim of yours was broken';
      case 'session_ended':
        return 'A session of yours was ended';
      case 'contention':
        return 'A conflict in your work';
      case 'change_not_applied':
        return 'A change was not applied';
      case 'notice':
        return item.ref.startsWith('placeholder:') ? 'A placeholder waits to be merged' : 'Notice';
      default:
        return 'Notice';
    }
  }
}
