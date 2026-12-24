import type {Claim, Conflict, Handoff, InboxItem, MemberRef, Notice, Problem, Request, RunStepRef, Session} from 'baton-ui/core';

/**
 * What the board reads, as contracts/mcp-tools.json defines it: `baton_board`'s BoardSnapshot and `baton_status`'s
 * StatusResult (the answer that rendered the board). The REST records inside them are baton-ui's generated types.
 */
export interface BoardSnapshot {
  readonly project: {readonly id: string; readonly key: string; readonly name: string} | null;
  readonly reader: LiveBoardReader;
  /** The console's address without a trailing slash: the only address the board opens, through the host. */
  readonly console_url: string;
  readonly limits: LiveBoardHoldLimits;
  readonly generated_at: string;
  readonly cursor: string;
  readonly changed: boolean;
  readonly sessions: readonly Session[];
  /** The step each session row names, by session id (R16.24, D547); a session with no such step has no key. */
  readonly run_steps?: Readonly<Record<string, RunStepRef>>;
  readonly claims: readonly Claim[];
  readonly my_conflicts: readonly Conflict[];
  readonly my_waits: readonly LiveBoardWait[];
  readonly waiting_for_me: readonly LiveBoardWaiter[];
  readonly my_pending_handoffs: readonly Handoff[];
  readonly handoff_items: readonly LiveBoardItemTitle[];
  readonly refresh_seconds: number;
}

/** Who is looking at the board, from the call's principal. */
export interface LiveBoardReader {
  /** Null for a service account. */
  readonly member: MemberRef | null;
  readonly organization: {readonly id: string; readonly name: string};
  /** The member's IANA time zone, else UTC: every time on the board is in it. */
  readonly time_zone: string;
  /** Never held or waited for a claim, and no session on a device other than a connector. */
  readonly first_time: boolean;
}

/** The project's effective policy, or the organization's defaults without a project. */
export interface LiveBoardHoldLimits {
  readonly lease_minutes: number;
  readonly connector_claim_lease_minutes: number;
  readonly max_hold_minutes: number;
}

/** A waiting claim of the reader's member and the `my_conflicts` claims it conflicts with. */
export interface LiveBoardWait {
  readonly claim: string;
  readonly blocked_by: readonly string[];
}

/** Someone waits on the reader for a claim: in its queue, by a handoff request, or both. */
export interface LiveBoardWaiter {
  /** A granted claim of the reader's member, in `claims`. */
  readonly claim: string;
  /** The waiting claim first in line, in `claims`, or null when only a request waits. */
  readonly first_waiter: string | null;
  /** The newest handoff request about this claim since it was granted, open or answered. */
  readonly request: Request | null;
  readonly since: string;
}

export interface LiveBoardItemTitle {
  readonly id: string;
  readonly title: string;
}

export interface StatusResult {
  /** The reader's session in this chat, or null when the chat has none. */
  readonly session: Session | null;
  readonly claims: readonly Claim[];
  readonly notices: readonly Notice[];
  readonly conflicts_for_me: readonly Conflict[];
  readonly pending_handoffs: readonly Handoff[];
  readonly inbox_open: number;
  readonly hooks_note?: string | null;
}

export interface InboxList {
  readonly items: readonly InboxItem[];
  readonly next_cursor: string | null;
}

/** A tool's answer through the host (MCP CallToolResult); a refusal is `isError` with `{problem}` (contracts/mcp.md). */
export interface ToolResult {
  readonly content?: readonly {readonly type: string; readonly text?: string}[];
  readonly structuredContent?: unknown;
  readonly isError?: boolean;
  readonly _meta?: Record<string, unknown>;
}

export interface ProblemAnswer {
  readonly problem: Problem;
}

/** The host context of MCP Apps 2026-01-26 (`ui/initialize` and `ui/notifications/host-context-changed`), the fields the board reads. */
export interface HostContext {
  readonly theme?: 'light' | 'dark';
  readonly displayMode?: string;
  readonly locale?: string;
  readonly timeZone?: string;
  readonly platform?: string;
  readonly deviceCapabilities?: {readonly touch?: boolean; readonly hover?: boolean};
}

export interface HostInfo {
  readonly name: string;
  readonly version?: string;
}
