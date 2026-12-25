import {DestroyRef, Injectable, computed, inject, signal} from '@angular/core';
import {Clock, LiveAnnouncer, READER_TIME_ZONE, type InboxItem, type Problem} from 'baton-ui';
import {
  actionProblem,
  boardProblem,
  changeSummary,
  consoleAddress,
  contextLine,
  firstTimeLine,
  needsYou,
  peopleOf,
  quietGrants,
  readerOf,
  withTextsAsWritten,
  type BoardRefusal,
  type Freshness,
} from './board-model';
import {BRIDGE_TRANSPORT, HostBridge, HostError, type InitializeResult} from './bridge';
import type {BoardSnapshot, HostContext, InboxList, ProblemAnswer, StatusResult, ToolResult} from './mcp-types';

const APP = {name: 'baton-board', version: '1'};
/** How long the board waits for the host's answer to `ui/initialize` before it says it needs a chat app. */
const INITIALIZE_MS = 4_000;
/** How long the host has after `ui/initialize` to send the tool's result, before the board reads on its own. */
const RESULT_GRACE_MS = 1_500;
const READ_TIMEOUT_MS = 15_000;
const RETRY_MS = 10_000;
const APPROVALS_MS = 60_000;

type Phase = 'starting' | 'loading' | 'live' | 'updating' | 'resuming' | 'stale' | 'failed' | 'refused' | 'no-host';

export type ActionOutcome = {readonly ok: true; readonly result: ToolResult} | {readonly ok: false; readonly message: string | null};

const problemOf = (result: ToolResult): Problem | null => {
  const answer = result.structuredContent as ProblemAnswer | undefined;
  return result.isError ? (answer?.problem ?? ({type: 'unavailable', title: 'baton did not answer', status: 503} as Problem)) : null;
};

/** "Claude" or "ChatGPT": the host's name in sentences, from its `hostInfo`. */
export function hostName(info: {name?: string} | null | undefined): string {
  const name = (info?.name ?? '').toLowerCase();
  return /chatgpt|openai/.test(name) ? 'ChatGPT' : 'Claude';
}

/**
 * The board's state: what baton answered, when, and whether the board is live, paused, stale or refused. Reads
 * `baton_board` every 10 seconds while the frame is visible (D29) and `baton_inbox` for approvals every 60 seconds,
 * stops while hidden and reads at once when shown again; runs the member's actions through the host and reads at
 * once after each.
 */
@Injectable()
export class BoardStore {
  private readonly clock = inject(Clock);
  /** The zone of this browser, until baton says the reader's. */
  private readonly hostZone = inject(READER_TIME_ZONE);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly bridge = new HostBridge(inject(BRIDGE_TRANSPORT));

  readonly host = signal<string>('Claude');
  readonly hostContext = signal<HostContext>({});
  readonly phase = signal<Phase>('starting');
  readonly snapshot = signal<BoardSnapshot | null>(null);
  readonly approvals = signal<readonly InboxItem[]>([]);
  readonly refusal = signal<BoardRefusal | null>(null);
  readonly pausedAt = signal<string | null>(null);
  /** The host hides the frame (visibilitychange, display mode hidden): the board says paused and calls nothing. */
  private readonly hidden = signal(false);
  /** The conflict cards the reader chose Wait on: one line each while it is the same conflict. */
  readonly folded = signal<ReadonlySet<string>>(new Set());
  /** The result of the reader's last action, said in place (`role="status"`). */
  readonly notice = signal<string | null>(null);

  private readonly status = signal<StatusResult | null>(null);
  private readonly input = signal<Record<string, unknown>>({});
  private timer: ReturnType<typeof setTimeout> | null = null;
  private approvalsTimer: ReturnType<typeof setTimeout> | null = null;
  private reading = false;
  private again = false;
  private visible = true;
  private acting = 0;
  private started = false;
  private statusArrived: (() => void) | null = null;

  readonly reader = computed(() => readerOf(this.status(), this.snapshot()));
  /** Every time on the board is in the reader's zone, as baton gives it (contracts/mcp-app.md). */
  readonly zone = computed(() => this.snapshot()?.reader.time_zone ?? this.hostContext().timeZone ?? this.hostZone);
  readonly consoleUrl = computed(() => consoleAddress(this.snapshot()));
  readonly projectName = computed(() => {
    const project = this.snapshot()?.project;
    return project ? project.name || project.key : null;
  });
  readonly cards = computed(() => {
    const snapshot = this.snapshot();
    return snapshot ? needsYou(snapshot, this.reader(), this.approvals(), this.folded(), this.clock.now(), this.zone()) : [];
  });
  readonly firstTime = computed(() => {
    const snapshot = this.snapshot();
    return snapshot ? firstTimeLine(snapshot) : null;
  });
  /** What baton gave the reader from the queue while this chat was quiet, from the answer that rendered the board. */
  readonly grants = computed(() => {
    const snapshot = this.snapshot();
    return snapshot ? quietGrants(this.status(), snapshot, this.clock.now(), this.zone()) : [];
  });
  readonly people = computed(() => {
    const snapshot = this.snapshot();
    return snapshot ? peopleOf(snapshot, this.reader()) : [];
  });
  readonly contextLine = computed(() => contextLine(this.cards(), this.people(), this.projectName() ?? 'this project'));
  readonly freshness = computed<Freshness>(() => {
    const phase = this.phase();
    const at = this.snapshot()?.generated_at ?? null;
    const shown = phase === 'updating' || phase === 'resuming' || phase === 'stale' || phase === 'loading' ? phase : 'live';
    // While hidden the board says paused from the moment the host hides it, not only once it is shown again (AC-166).
    if (this.hidden() && at) return {phase: 'paused', at, pausedAt: this.pausedAt()};
    return {phase: !at && shown !== 'stale' ? 'loading' : shown, at, pausedAt: this.pausedAt()};
  });

  constructor() {
    const destroy = inject(DestroyRef);
    const onVisibility = () => this.setVisible(document.visibilityState === 'visible');
    document.addEventListener('visibilitychange', onVisibility);
    destroy.onDestroy(() => {
      document.removeEventListener('visibilitychange', onVisibility);
      this.clearTimers();
      this.bridge.close();
    });
    this.bridge.on('ui/notifications/tool-input', (params) => this.input.set((params['arguments'] as Record<string, unknown>) ?? {}));
    this.bridge.on('ui/notifications/tool-result', (params) => this.takeStatus(params as ToolResult));
    this.bridge.on('ui/notifications/host-context-changed', (params) => this.takeContext(params as HostContext));
    this.bridge.on('ui/resource-teardown', () => this.clearTimers());
  }

  /** Connects to the host and starts reading. */
  async start(): Promise<void> {
    if (this.started) return;
    this.started = true;
    let init: InitializeResult;
    try {
      init = await Promise.race([
        this.bridge.initialize(APP),
        new Promise<never>((_, reject) => setTimeout(() => reject(new HostError(-32001, 'no host', true)), INITIALIZE_MS)),
      ]);
    } catch {
      this.phase.set('no-host');
      return;
    }
    this.host.set(hostName(init.hostInfo));
    this.takeContext(init.hostContext);
    this.phase.set('loading');
    // The host sends the tool's input and result after initialized; the first read waits a moment for them, and
    // reads at once when they come (takeStatus).
    if (!this.status()) await new Promise<void>((resolve) => {
      this.statusArrived = resolve;
      setTimeout(resolve, RESULT_GRACE_MS);
    });
    this.statusArrived = null;
    if (!this.snapshot() && !this.reading) void this.read();
    void this.readApprovals();
  }

  /** Reads the board now; a read already out is followed by one more. */
  async read(): Promise<void> {
    if (this.reading) {
      this.again = true;
      return;
    }
    this.reading = true;
    this.cancelRead();
    const before = this.snapshot();
    try {
      const result = await this.bridge.callTool('baton_board', this.boardArgs(before), {timeoutMs: READ_TIMEOUT_MS});
      const problem = problemOf(result);
      if (problem) {
        this.refuse(problem);
        return;
      }
      // The structured content frames every text for the model; the board shows people the texts as written (_meta).
      const next = withTextsAsWritten(result.structuredContent as BoardSnapshot, result._meta);
      this.clock.syncWithServer(new Date(next.generated_at));
      this.refusal.set(null);
      if (!before || next.changed || next.cursor !== before.cursor) {
        this.snapshot.set(next);
        if (before) {
          const change = changeSummary(before, next, this.reader());
          if (change.summary || change.events.length) this.announcer.summarize(change.summary, Date.now(), change.events);
        }
      } else {
        this.snapshot.set({...before, generated_at: next.generated_at});
      }
      this.pausedAt.set(null);
      if (!this.acting) this.phase.set('live');
      this.schedule((next.refresh_seconds || 10) * 1000);
    } catch {
      this.phase.set(this.snapshot() ? 'stale' : 'failed');
      this.schedule(RETRY_MS);
    } finally {
      this.reading = false;
      if (this.again) {
        this.again = false;
        void this.read();
      }
    }
  }

  /**
   * One of the member's actions through the host, which asks the member to confirm it. The board shows the
   * consequence before, and the outcome after, in place; the board is read again at once.
   */
  async act(tool: string, args: Record<string, unknown>): Promise<ActionOutcome> {
    this.acting++;
    this.phase.set('updating');
    this.notice.set(null);
    const session = this.reader().sessionId;
    try {
      const result = await this.bridge.callTool(tool, session ? {session, ...args} : args);
      const problem = problemOf(result);
      if (problem) return {ok: false, message: actionProblem({problem}, {host: this.host()})};
      return {ok: true, result};
    } catch (error) {
      const canceled = error instanceof HostError && error.canceled;
      return {ok: false, message: actionProblem(canceled ? {canceled: true} : {blocked: true}, {host: this.host()})};
    } finally {
      this.acting--;
      await this.read();
      if (!this.acting && this.phase() === 'updating') this.phase.set('live');
    }
  }

  /** Wait on a conflict: the card folds to one line; baton is told nothing, the waiting claim is the wait. */
  fold(key: string): void {
    this.folded.update((keys) => new Set([...keys, key]));
  }

  unfold(key: string): void {
    this.folded.update((keys) => new Set([...keys].filter((one) => one !== key)));
  }

  /** Opens the console's address that baton gave, through the host; nothing else is ever linked. */
  async openConsole(path: string): Promise<void> {
    const base = this.consoleUrl();
    if (!base) return;
    await this.bridge.openLink(`${base}${path}`).catch(() => undefined);
  }

  sizeChanged(width: number, height: number): void {
    this.bridge.sizeChanged(width, height);
  }

  private boardArgs(before: BoardSnapshot | null): Record<string, unknown> {
    const project = (this.input()['project'] as string | undefined) ?? this.status()?.session?.project?.key ?? before?.project?.key;
    return {...(project ? {project} : {}), ...(before ? {since: before.cursor} : {})};
  }

  private async readApprovals(): Promise<void> {
    if (this.approvalsTimer) clearTimeout(this.approvalsTimer);
    this.approvalsTimer = null;
    try {
      const result = await this.bridge.callTool('baton_inbox', {kind: 'approval', done: false}, {timeoutMs: READ_TIMEOUT_MS});
      // Approvals that did not load are neither shown nor counted; the next read is in 60 seconds.
      this.approvals.set(problemOf(result) ? [] : ((result.structuredContent as InboxList | undefined)?.items ?? []));
    } catch {
      this.approvals.set([]);
    }
    if (this.visible && this.phase() !== 'refused' && this.phase() !== 'no-host') this.approvalsTimer = setTimeout(() => void this.readApprovals(), APPROVALS_MS);
  }

  /** The answer that rendered the board: this chat's session and its notices. Its text part is the model's, not the board's. */
  private takeStatus(result: ToolResult): void {
    if (!result.isError && result.structuredContent) this.status.set(result.structuredContent as StatusResult);
    this.statusArrived?.();
  }

  private takeContext(context: HostContext): void {
    const merged = {...this.hostContext(), ...context};
    this.hostContext.set(merged);
    const root = document.documentElement;
    if (merged.theme === 'dark' || merged.theme === 'light') root.dataset['theme'] = merged.theme;
    if (merged.locale) root.lang = merged.locale.split('-')[0] || 'en';
    if (context.displayMode === 'hidden') this.setVisible(false);
    else if (context.displayMode) this.setVisible(document.visibilityState !== 'hidden');
  }

  private refuse(problem: Problem): void {
    const project = this.projectName() ?? (this.input()['project'] as string | undefined) ?? this.status()?.session?.project?.key ?? null;
    const refusal = boardProblem(problem, {host: this.host(), project});
    if (refusal) {
      this.refusal.set(refusal);
      this.phase.set('refused');
      return;
    }
    this.phase.set(this.snapshot() ? 'stale' : 'failed');
    this.schedule(RETRY_MS);
  }

  private setVisible(visible: boolean): void {
    if (visible === this.visible) return;
    this.visible = visible;
    this.hidden.set(!visible);
    if (!visible) {
      this.clearTimers();
      this.pausedAt.set(this.clock.now().toISOString());
      return;
    }
    if (this.phase() === 'refused' || this.phase() === 'no-host' || this.phase() === 'starting') return;
    if (this.snapshot()) this.phase.set('resuming');
    void this.read();
    void this.readApprovals();
  }

  private schedule(ms: number): void {
    this.cancelRead();
    if (this.visible) this.timer = setTimeout(() => void this.read(), ms);
  }

  private cancelRead(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }

  private clearTimers(): void {
    this.cancelRead();
    if (this.approvalsTimer) clearTimeout(this.approvalsTimer);
    this.approvalsTimer = null;
  }

}
