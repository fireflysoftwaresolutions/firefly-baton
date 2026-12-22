import {absoluteTime, agentName, claimPattern, count, firstName, listOf, ordinal, possessive, type Claim, type Device, type Handoff, type Session, type Token} from 'baton-ui';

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

const dayOf = (at: Date, now: Date, zone: string) => absoluteTime(at, now, zone).replace(/, \d\d:\d\d$/, '');

/** The Now cell of a device: the liveliest of its sessions with their count, or when it last worked. */
export interface NowWords {
  readonly state: 'active' | 'idle' | 'stale' | null;
  readonly text: string;
  readonly warn: boolean;
}

/** "2 live sessions" (some active), "1 idle session", "1 stale session", "Last session Dec 18", "No call yet". */
export function nowWords(device: Device, sessions: readonly Session[], now: Date, zone: string): NowWords {
  const live = sessions.filter((session) => session.state !== 'ended');
  if (live.some((session) => session.state === 'active')) return {state: 'active', text: count(live.length, 'live session'), warn: false};
  if (live.some((session) => session.state === 'idle')) return {state: 'idle', text: count(live.length, 'idle session'), warn: false};
  if (live.length) return {state: 'stale', text: count(live.length, 'stale session'), warn: true};
  if (device.last_seen_at) return {state: null, text: `Last session ${dayOf(new Date(device.last_seen_at), now, zone)}`, warn: false};
  return {state: null, text: device.kind === 'connector' ? 'No call yet' : 'No session yet', warn: false};
}

/** The agents that ran sessions on a device, each named once, in the order they first ran. */
export function agentsOn(sessions: readonly Session[]): string[] {
  const names: string[] = [];
  for (const session of sessions) {
    const name = agentName(session.agent);
    if (name && !names.includes(name)) names.push(name);
  }
  return names;
}

/** The Kind cell: "macOS 15", "Cloud environment", "Connector, signed in through Claude", "Connector, token until Jan 20". */
export function kindWords(device: Device, token: ConnectorToken | null, now: Date, zone: string): string {
  if (device.kind === 'cloud') return 'Cloud environment';
  if (device.kind !== 'connector') return platformWords(device);
  if (!token || token.kind === 'oauth') return 'Connector, signed in through Claude';
  return `Connector, token until ${dayOf(token.ends, now, zone)}`;
}

/** "Ends Mar 18; last used Dec 18" for a token in a device's sheet. */
export function tokenFact(token: Token, now: Date, zone: string): string {
  const used = token.last_used_at ? `last used ${dayOf(new Date(token.last_used_at), now, zone)}` : 'never used';
  return `Ends ${dayOf(new Date(token.expires_at), now, zone)}; ${used}`;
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

/** The context of "Yours": "2 machines and 1 chat connector act for you; lea-mbp is active now". */
export function devicesContext(devices: readonly Device[], activeNames: readonly string[]): string {
  const machines = devices.filter((device) => device.kind !== 'connector' && device.status === 'active').length;
  const connectors = devices.filter((device) => device.kind === 'connector' && device.status === 'active').length;
  if (!machines && !connectors) return 'Nothing acts for you yet';
  const things = [machines ? count(machines, 'machine') : null, connectors ? count(connectors, 'chat connector') : null].filter((one): one is string => !!one);
  const head = `${things.join(' and ')} ${machines + connectors === 1 ? 'acts' : 'act'} for you`;
  if (activeNames.length) return `${head}; ${listOf(activeNames)} ${activeNames.length === 1 ? 'is' : 'are'} active now`;
  if (!connectors) return `${head}; no chat connector`;
  if (!machines) return `${head}; no machine yet`;
  return head;
}

/** The context of "Everyone's": "10 devices and connectors in Acme, 6 with live sessions". */
export function everyoneContext(organization: string, devices: readonly Device[], withLive: number): string {
  const active = devices.filter((device) => device.status === 'active').length;
  return `${count(active, 'device and connector', 'devices and connectors')} in ${organization}, ${withLive} with live sessions`;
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
