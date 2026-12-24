import {absoluteTime, agentName, claimPattern, count, firstName, isDirect, isDirectSession, listOf, ordinal, possessive, type Agent, type Claim, type Device, type Handoff, type Session, type Token, chatAgentName} from 'baton-ui';
import {canDo} from '../teams/teams-model';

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

/** An agent's Now when its sessions could not be read. */
const NOW_NOT_KNOWN = 'Not known';
/** Hosts of chat agents, named by their app wherever My agents lists them. */
const CHAT_HOSTS = new Set(['claude', 'claude_ai', 'claude_desktop', 'chatgpt']);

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

/** An agent as My agents names it: a chat agent by its app ("Claude in claude.ai", D284), else its product. */
export function sessionAgentName(session: Session): string {
  return session.device.kind === 'connector' ? chatAgentName(session.agent) : agentName(session.agent);
}

/** The agents that ran sessions on a device, each named once, in the order they first ran. */
export function agentsOn(sessions: readonly Session[]): string[] {
  const names: string[] = [];
  // The reader herself in a terminal (host_kind direct) is no agent that ran there (D726).
  for (const session of sessions.filter((one) => !isDirectSession(one))) {
    const name = sessionAgentName(session);
    if (name && !names.includes(name)) names.push(name);
  }
  return names;
}

/** How the reader's chats signed in: "signed in through Claude", or "token until Jan 20" (D45). */
export function signInWords(token: ConnectorToken | null, now: Date, zone: string): string {
  return !token || token.kind === 'oauth' ? 'signed in through Claude' : `token until ${dayOf(token.ends, now, zone)}`;
}

/** The Kind cell: "macOS 15", "Cloud environment", "In your chats, signed in through Claude", "In your chats, token until Jan 20". */
export function kindWords(device: Device, token: ConnectorToken | null, now: Date, zone: string): string {
  if (device.kind === 'cloud') return 'Cloud environment';
  if (device.kind !== 'connector') return platformWords(device);
  // A chat agent runs in the reader's chats, never "a connector" (console.md, My agents).
  return `In your chats, ${signInWords(token, now, zone)}`;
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

/** One agent on My agents: its own label (a chat agent by its app), what it can do, and whether it works now. */
export interface AgentRow {
  readonly agent: Agent;
  /** The computer or connector it runs on, for Manage; null when its place is not known. */
  readonly place: Device | null;
  readonly name: string;
  readonly canDo: string;
  readonly now: {readonly working: boolean; readonly text: string};
}

/** Where agents run for the reader: their chats, or one computer, with the agents that ran there. */
export interface AgentGroup {
  readonly key: string;
  readonly heading: string;
  readonly chats: boolean;
  /** The connectors or the computer of the group, for Manage. */
  readonly devices: readonly Device[];
  readonly agents: readonly AgentRow[];
  /** The muted line of a group no agent has run in, which keeps its place so it can be renamed or revoked. */
  readonly empty: string | null;
}

/**
 * The reader's agents grouped under where they run (console.md, My agents; R46.9): the chats first, then each computer
 * by name. An agent is one host on one device or connector, found by its device (or, from a server that does not name
 * it yet, by its sessions'); a computer or connector on which no agent has run keeps its group with one muted line.
 * An agent with no known place (no device named and none of its sessions among those read, or a device the page does
 * not list) is listed last, in a group of its own, so My agents never hides one (D597, D616). `sessions` is null when they could not be read: Now is not known.
 */
export function agentGroups(devices: readonly Device[], agents: readonly Agent[], sessions: readonly Session[] | null, readerId: string | null, now: Date, zone: string): AgentGroup[] {
  const mine = devices.filter((device) => device.status === 'active' && (!readerId || device.member?.id === readerId));
  const read = sessions ?? [];
  const placeOf = (agent: Agent) => agent.device?.id ?? read.find((session) => session.agent?.id === agent.id)?.device.id ?? null;
  const rowOf = (agent: Agent, chats: boolean): AgentRow => {
    const name = chats ? chatAgentName(agent) : agentName(agent);
    const capable = canDo(agent.capabilities ?? []);
    const place = mine.find((device) => device.id === placeOf(agent)) ?? null;
    if (!sessions) return {agent, place, name, canDo: capable, now: {working: false, text: NOW_NOT_KNOWN}};
    const ran = sessions.filter((session) => session.agent?.id === agent.id);
    const working = ran.some((session) => session.state === 'active' || session.state === 'idle');
    const last = ran.map((session) => session.last_seen_at).sort().at(-1);
    return {agent, place, name, canDo: capable, now: {working, text: working ? 'Working' : last ? `Last worked ${dayOf(new Date(last), now, zone)}` : 'No session yet'}};
  };
  // The reader herself in the console or a terminal (host_kind direct) is never one of her agents (D726).
  const ownAgents = agents.filter((agent) => (!readerId || agent.member?.id === readerId) && !isDirect(agent));
  const connectors = mine.filter((device) => device.kind === 'connector');
  const groups: AgentGroup[] = [];
  if (connectors.length) {
    const ids = new Set(connectors.map((device) => device.id));
    const rows = ownAgents.filter((agent) => ids.has(placeOf(agent) ?? '')).map((agent) => rowOf(agent, true));
    const signedIn = connectors.map((device) => device.created_at).sort()[0];
    groups.push({
      key: 'chats',
      heading: 'In your chats',
      chats: true,
      devices: connectors,
      agents: rows,
      empty: rows.length ? null : `${signedIn ? `Signed in ${dayOf(new Date(signedIn), now, zone)}. ` : ''}No chat has called baton yet: ask Claude “what is on the baton board?”`,
    });
  }
  for (const device of mine.filter((one) => one.kind !== 'connector').sort((a, b) => a.name.localeCompare(b.name))) {
    const rows = ownAgents.filter((agent) => placeOf(agent) === device.id).map((agent) => rowOf(agent, false));
    const ownCommands = device.last_seen_at ? ` Your own baton commands ran here last on ${dayOf(new Date(device.last_seen_at), now, zone)}.` : '';
    groups.push({
      key: device.id,
      heading: device.kind === 'cloud' ? `${device.name} · Cloud environment` : `${device.name} · ${platformWords(device)}`,
      chats: false,
      devices: [device],
      agents: rows,
      empty: rows.length ? null : `No agent has run here.${ownCommands}`,
    });
  }
  // An agent whose place the page does not list (none named, or a device revoked, inactive or past the rows read)
  // is listed and counted under Place not known yet, so My agents never hides one (D597, D616).
  const listed = new Set(groups.flatMap((group) => group.devices.map((one) => one.id)));
  const unplaced = ownAgents.filter((agent) => !listed.has(placeOf(agent) ?? ''));
  if (unplaced.length) {
    // A chat agent keeps the name of its app here too: its host tells it apart.
    groups.push({key: 'unplaced', heading: 'Place not known yet', chats: false, devices: [], agents: unplaced.map((agent) => rowOf(agent, CHAT_HOSTS.has(agent.host_kind))), empty: null});
  }
  return groups;
}

/**
 * My agents' context line (console.md, My agents; D262, AC-433): the agents it lists, chats first, and how many work
 * now: "2 agents act for you: 1 in your chats and 1 on your computer; 2 are working now". A device or connector on
 * which no agent has run counts none; "computers" when the agents run on more than one.
 */
export function agentsContext(groups: readonly AgentGroup[]): string {
  const chats = groups.filter((group) => group.chats).reduce((sum, group) => sum + group.agents.length, 0);
  const computers = groups.filter((group) => !group.chats && group.devices.length && group.agents.length);
  const onComputers = computers.reduce((sum, group) => sum + group.agents.length, 0);
  const unplaced = groups.filter((group) => !group.chats && !group.devices.length).reduce((sum, group) => sum + group.agents.length, 0);
  const total = chats + onComputers + unplaced;
  if (!total) return 'No agent acts for you yet';
  const where = listOf(
    [chats ? `${chats} in your chats` : null, onComputers ? `${onComputers} on your ${computers.length > 1 ? 'computers' : 'computer'}` : null, unplaced ? `${unplaced} with no known place` : null].filter(
      (part): part is string => !!part,
    ),
  );
  const rows = groups.flatMap((group) => group.agents);
  const head = `${count(total, 'agent')} ${total === 1 ? 'acts' : 'act'} for you: ${where}`;
  // Sessions that could not be read say nothing of who works now.
  if (rows.some((row) => row.now.text === NOW_NOT_KNOWN)) return head;
  const working = rows.filter((row) => row.now.working).length;
  return `${head}; ${working ? `${working} ${working === 1 ? 'is' : 'are'} working now` : 'none is working now'}`;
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
