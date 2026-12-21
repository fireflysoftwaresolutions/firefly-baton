import {absoluteTime, claimPattern, count, firstName, listOf, ordinal, possessive, relativeTime, type Claim, type Device, type Handoff, type Session, type Token} from 'baton-ui';

const PLATFORMS: Record<string, string> = {macos: 'macOS', windows: 'Windows', linux: 'Linux', cloud: 'Cloud', connector: 'Connector'};

/** "macOS 15", "Windows 11", "claude.ai". */
export function platformWords(device: Device): string {
  if (device.kind === 'connector') return device.connector_host ?? 'chat app';
  const platform = device.platform ? PLATFORMS[device.platform] ?? device.platform : null;
  return [platform, device.os_version].filter(Boolean).join(' ') || 'unknown platform';
}

/** The words for a token's scopes, as the form names them (the scope keys are never shown). */
export const SCOPE_WORDS: Record<string, string> = {
  read: 'See the board, work items and plans',
  claims: 'Claim and release paths',
  handoffs: 'Send and answer handoffs',
  inbox: 'Read and answer your inbox',
  work: 'Start and change work items',
  plans: 'Write and revise plans',
  ledger: 'Record results, checks and decisions',
  'journal:read': 'Read the journal of your projects',
  'journal:export': 'Export the journal',
  import: 'Import a devkit handoff repository',
  admin: 'Administer the organization',
};

/** The scopes a connector token may carry, in the form's order, and which the form preselects (D45). */
export const CONNECTOR_SCOPES = [
  {scope: 'read', on: true},
  {scope: 'claims', on: true},
  {scope: 'handoffs', on: true},
  {scope: 'inbox', on: true},
  {scope: 'work', on: false},
  {scope: 'plans', on: false},
  {scope: 'ledger', on: false},
  {scope: 'journal:read', on: false},
] as const;

export type ConnectorScope = (typeof CONNECTOR_SCOPES)[number]['scope'];

/** "1 live session · signed in Nov 2" or "no live session · last session Dec 18". */
export function deviceLine(device: Device, live: number, now: Date, zone: string): string {
  const sessions = live ? count(live, 'live session') : 'no live session';
  if (live && device.created_at) return `${sessions} · signed in ${absoluteTime(new Date(device.created_at), now, zone)}`;
  if (device.last_seen_at) return `${sessions} · last session ${absoluteTime(new Date(device.last_seen_at), now, zone)}`;
  return device.created_at ? `${sessions} · signed in ${absoluteTime(new Date(device.created_at), now, zone)}` : sessions;
}

export type ConnectorToken = {readonly kind: 'oauth'} | {readonly kind: 'token'; readonly ends: Date; readonly state: 'ok' | 'soon' | 'expired'};

/** How a connector signed in: through Claude (OAuth), or with a baton token that ends (D45). */
export function connectorToken(tokens: readonly Token[], now: Date): ConnectorToken {
  const token = tokens.filter((one) => one.kind === 'connector' && !one.revoked_at).sort((a, b) => b.expires_at.localeCompare(a.expires_at))[0];
  if (!token) return {kind: 'oauth'};
  const ends = new Date(token.expires_at);
  const left = ends.getTime() - now.getTime();
  return {kind: 'token', ends, state: left <= 0 ? 'expired' : left <= 7 * 24 * 3600_000 ? 'soon' : 'ok'};
}

/** "token · ends Jan 20 (in 30 days)", "signed in through Claude". */
export function connectorLine(token: ConnectorToken, now: Date, zone: string): string {
  if (token.kind === 'oauth') return 'signed in through Claude';
  return `token · ends ${absoluteTime(token.ends, now, zone)} (${relativeTime(token.ends, now)})`;
}

/** The answer of "Yours": "You have 2 devices and no connector yet. lea-mbp is active now." */
export function ownAnswer(devices: readonly Device[], activeNames: readonly string[]): string {
  const machines = devices.filter((device) => device.kind !== 'connector' && device.status === 'active');
  const connectors = devices.filter((device) => device.kind === 'connector' && device.status === 'active');
  if (!machines.length && !connectors.length) return 'No devices yet.';
  const connectorWords = connectors.length ? count(connectors.length, 'connector') : 'no connector yet';
  const head = `You have ${count(machines.length, 'device')} and ${connectorWords}.`;
  if (!activeNames.length) return head;
  return `${head} ${listOf(activeNames)} ${activeNames.length === 1 ? 'is' : 'are'} active now.`;
}

/** The answer of "Everyone's": "Acme has 7 devices and 2 connectors. 6 sessions run on them now." */
export function everyoneAnswer(organization: string, devices: readonly Device[], liveSessions: number): string {
  const machines = devices.filter((device) => device.kind !== 'connector' && device.status === 'active').length;
  const connectors = devices.filter((device) => device.kind === 'connector' && device.status === 'active').length;
  return `${organization} has ${count(machines, 'device')} and ${count(connectors, 'connector')}. ${count(liveSessions, 'session')} ${liveSessions === 1 ? 'runs' : 'run'} on them now.`;
}

export interface SessionClaims {
  readonly session: Session;
  readonly claims: readonly Claim[];
  readonly queues: ReadonlyMap<string, readonly Claim[]>;
  readonly handoffs: ReadonlyMap<string, Handoff>;
}

/**
 * What revoking a device does to its live sessions, computed as End a session does (C13, F6): "No session runs on it
 * now, so no claim is released." or "Its 2 live sessions end. src/api/** and docs/refunds.md stay in Ana’s handoff to
 * Lea Park." or "…are released, and Ben Okafor, 1st waiting, gets src/api/users.py."
 */
export function revokeSessionsLine(live: readonly SessionClaims[], readerId: string | null): string {
  if (!live.length) return 'No session runs on it now, so no claim is released.';
  const head = `Its ${count(live.length, 'live session')} ${live.length === 1 ? 'ends' : 'end'}.`;
  const held = live.flatMap((entry) => entry.claims.filter((claim) => claim.state === 'granted').map((claim) => ({claim, entry})));
  if (!held.length) return `${head} ${live.length === 1 ? 'It holds' : 'They hold'} no claims.`;
  const parts: string[] = [];
  const carried = held.filter(({claim, entry}) => claim.carried_by && entry.handoffs.has(claim.carried_by));
  if (carried.length) {
    const handoff = carried[0].entry.handoffs.get(carried[0].claim.carried_by!)!;
    const sender = firstName(handoff.sender.member?.display_name ?? 'the sender');
    const receiver = handoff.receiver.member ? (handoff.receiver.member.id === readerId ? 'you' : handoff.receiver.member.display_name) : 'its receiver';
    parts.push(`${listOf(carried.map(({claim}) => claimPattern(claim)))} ${carried.length === 1 ? 'stays' : 'stay'} in ${possessive(sender)} handoff to ${receiver}.`);
  }
  const released = held.filter((entry) => !carried.includes(entry));
  if (released.length) {
    const first = released.map(({claim, entry}) => entry.queues.get(claim.id)?.[0]).find((waiter): waiter is Claim => !!waiter);
    const what = listOf(released.map(({claim}) => claimPattern(claim)));
    parts.push(
      first
        ? `${what} ${released.length === 1 ? 'is' : 'are'} released, and ${first.holder.member?.display_name ?? 'the first waiter'}, ${ordinal(first.queue_position ?? 1)} waiting, gets ${claimPattern(first)}.`
        : `${what} ${released.length === 1 ? 'is' : 'are'} released.`,
    );
  }
  return `${head} ${parts.join(' ')}`;
}

/** The instructions under a token shown once (D45, mcp-auth.md). */
export function pasteSteps(mcpUrl: string): string {
  return `In claude.ai or Claude Desktop, open Customize, then Connectors, then Add custom connector. Name it baton and paste ${mcpUrl}. Add a request header: name Authorization, value Bearer and the token, as you copied it. Save, then ask Claude in a chat “what is on the baton board?”`;
}
