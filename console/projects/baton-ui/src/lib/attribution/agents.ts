import type {AgentRef, DeviceRef, Session} from '../api';

/**
 * Every host kind the server sends (contracts/openapi.yaml, SessionStartRequest.host_kind): the hook and SDK hosts, the
 * person herself (direct), and an MCP client as mcp:<host>, by the connector hosts baton tells apart (claude.ai and
 * Claude Desktop through the one Claude connector, D791; any client it cannot tell, other). A server test reads this
 * list against the contract and those hosts, so a new host kind fails until the tables below name it.
 */
export const HOST_KINDS = [
  'claude-code',
  'codex',
  'claude-agent-sdk',
  'openai-agents-sdk',
  'direct',
  'mcp:claude-ai',
  'mcp:claude-desktop',
  'mcp:chatgpt',
  'mcp:claude-code',
  'mcp:codex',
  'mcp:vscode',
  'mcp:other',
] as const;
export type HostKind = (typeof HOST_KINDS)[number];
type McpHostKind = Extract<HostKind, `mcp:${string}`>;

/** An agent's product by its host kind, as people know it; direct is the person herself, never an agent (D726). */
const HOSTS: Readonly<Record<Exclude<HostKind, 'direct'>, string>> = {
  'claude-code': 'Claude Code',
  codex: 'Codex',
  'claude-agent-sdk': 'Claude Agent SDK',
  'openai-agents-sdk': 'OpenAI Agents SDK',
  'mcp:claude-ai': 'Claude',
  'mcp:claude-desktop': 'Claude Desktop',
  'mcp:chatgpt': 'ChatGPT',
  'mcp:claude-code': 'Claude Code',
  'mcp:codex': 'Codex',
  'mcp:vscode': 'VS Code',
  'mcp:other': 'MCP client',
};

/** A chat agent's app, where it runs for its person: "Claude in claude.ai" (console.md, Live; D284). */
const CHAT_APPS: Readonly<Partial<Record<HostKind, string>>> = {
  'mcp:claude-ai': 'Claude in claude.ai',
  'mcp:claude-desktop': 'Claude Desktop',
  'mcp:chatgpt': 'ChatGPT',
};

/** The surface an MCP client runs on, as the server names it beside its sessions (Session.surface, R38, R12.1). */
const SURFACES: Readonly<Record<McpHostKind, string>> = {
  'mcp:claude-ai': 'claude.ai',
  'mcp:claude-desktop': 'Claude Desktop',
  'mcp:chatgpt': 'ChatGPT',
  'mcp:claude-code': 'Claude Code',
  'mcp:codex': 'Codex',
  'mcp:vscode': 'VS Code',
  'mcp:other': 'MCP client',
};

/** The surfaces of the one Claude connector: claude.ai in a browser, Claude Desktop's chat and Cowork (D791). */
const CLAUDE_SURFACES = new Set(['claude.ai', 'Claude Desktop']);

const named = (table: Readonly<Partial<Record<HostKind, string>>>, host_kind: string): string | undefined => (Object.hasOwn(table, host_kind) ? table[host_kind as HostKind] : undefined);

/** The name people know an agent by: its label, or its host's product name ("claude-code" → "Claude Code"). */
export function agentName(agent: Pick<AgentRef, 'host_kind' | 'label'> | null | undefined): string {
  if (!agent) return 'an agent';
  if (agent.label) return agent.label;
  return named(HOSTS, agent.host_kind) ?? agent.host_kind.replace(/[_-]+/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
}

/** Whether a host kind is a chat app's, whose agent the console names by its app (D284). */
export function isChatHost(host_kind: string): boolean {
  return named(CHAT_APPS, host_kind) !== undefined;
}

/**
 * "Claude chat", "ChatGPT chat": a chat by the surface it runs on, never by how its host was detected (D1039).
 * claude.ai, Claude Desktop's chat and Cowork share one connector, so every chat through it is a Claude chat.
 */
export function chatOnSurface(surface: string): string {
  return CLAUDE_SURFACES.has(surface) ? 'Claude chat' : `${surface} chat`;
}

/**
 * A chat agent by its app, never as a connector (D284): a label that says more than its product ("Claude Cowork"),
 * else its app ("Claude in claude.ai", "ChatGPT").
 */
export function chatAgentName(agent: Pick<AgentRef, 'host_kind' | 'label'> | null | undefined): string {
  if (!agent) return 'an agent in your chats';
  if (agent.label && agent.label !== named(HOSTS, agent.host_kind)) return agent.label;
  return named(CHAT_APPS, agent.host_kind) ?? agentName(agent);
}

/**
 * "Claude Code on ana-mbp", "Claude Cowork" (a chat agent, by its app), "Claude Code on the web", "in the console"; the
 * person herself, never as an agent, "in the console" or "in a terminal on lea-mbp" after her name (D726).
 */
export function agentOnDevice(agent: Pick<AgentRef, 'host_kind' | 'label'> | null | undefined, device: DeviceRef | null | undefined): string {
  if (isDirect(agent)) return directWhere(device);
  const name = agentName(agent);
  switch (device?.kind) {
    case 'connector':
      return chatAgentName(agent);
    case 'cloud':
      // One name on every screen: the one every list of agents gives it (AC-434).
      return `${name} on the web`;
    case 'web_console':
      return 'in the console';
    case 'local':
      return `${name} on ${device.name}`;
    default:
      return name;
  }
}

/**
 * An agent as every list of agents names it (R46.9, AC-434): its own label and where it runs, "Claude Code on lea-mbp",
 * "Claude Code on the web"; a chat agent by its label, or by its app when the label is only the product's name
 * ("Claude in claude.ai", D284). The device beside the agent stands in for one the agent does not carry yet.
 */
export function agentListName(agent: Pick<AgentRef, 'host_kind' | 'label' | 'device'>, device: DeviceRef | null = null): string {
  const where = agent.device ?? device;
  if (isDirect(agent)) return directWhere(where);
  const name = agentName(agent);
  switch (where?.kind) {
    case 'connector':
      return chatAgentName(agent);
    case 'cloud':
      return `${name} on the web`;
    case 'local':
      return `${name} on ${where.name}`;
    default:
      return isChatHost(agent.host_kind) ? chatAgentName(agent) : name;
  }
}

/**
 * The session an agent worked in, as a sentence names it after its person's name: a chat by the surface it runs on, as
 * chatName names it ("Claude chat"), on a connector or by a chat app's host when the agent names no device; the person
 * herself by where she works ("session in a terminal on ben-xps", D726); any other host as its agent's session, with
 * where it runs ("Codex session on ben-xps", "Claude Code session on the web").
 */
export function agentSessionName(agent: Pick<AgentRef, 'host_kind' | 'label' | 'device'>): string {
  const where = agent.device;
  if (isDirect(agent)) return `session ${directWhere(where)}`;
  if (where ? where.kind === 'connector' : isChatHost(agent.host_kind)) return chatOnSurface(named(SURFACES, agent.host_kind) ?? agentName({...agent, label: ''}));
  const name = agentName(agent);
  if (where?.kind === 'local') return `${name} session on ${where.name}`;
  if (where?.kind === 'cloud') return `${name} session on the web`;
  return `${name} session`;
}

/**
 * Whether the record is the person herself, her console sign-in or her CLI outside an agent (host_kind direct, D726):
 * never an agent, so no list counts or offers it. A session takes its agent's host kind, so a session answers too.
 */
export function isDirect(record: Pick<AgentRef, 'host_kind'> | null | undefined): boolean {
  return record?.host_kind === 'direct';
}

/** Whether a session is the person's own, in the console or a terminal, by its host or its agent's (D726). */
export function isDirectSession(session: Pick<Session, 'host_kind'> & {readonly agent?: Pick<AgentRef, 'host_kind'> | null}): boolean {
  return isDirect(session) || isDirect(session.agent);
}

/** Where the person herself works, for a direct record: "in the console", "in a terminal on lea-mbp" (D726). */
function directWhere(device: DeviceRef | null | undefined): string {
  return device && device.kind !== 'web_console' ? `in a terminal on ${device.name}` : 'in the console';
}

/**
 * Who acts, after a person's name in a sentence ("made by Ana Ruiz …", "Held by: You, …"): "with Claude Code on
 * ana-mbp"; the person herself, never as an agent, "in the console" or "in a terminal on lea-mbp" (D726).
 */
export function actingWords(agent: Pick<AgentRef, 'host_kind' | 'label'> | null | undefined, device: DeviceRef | null | undefined): string {
  const where = agentOnDevice(agent, device);
  return isDirect(agent) || device?.kind === 'web_console' ? where : `with ${where}`;
}

/** A session sheet's title: "Claude Code on ana-mbp"; a direct session by its person, "Lea Park in the console" (D726). */
export function sessionTitle(session: Pick<Session, 'agent' | 'device' | 'host_kind' | 'member' | 'on_behalf_of'>): string {
  const where = agentOnDevice(session.agent, session.device);
  if (!isDirectSession(session)) return where;
  return `${session.member?.display_name ?? session.on_behalf_of?.display_name ?? 'A service account'} ${where}`;
}

/** The icon of a device kind. */
export function deviceIcon(device: DeviceRef | null | undefined): 'laptop' | 'cloud' | 'plug' | 'user' {
  switch (device?.kind) {
    case 'cloud':
      return 'cloud';
    case 'connector':
      return 'plug';
    case 'web_console':
      return 'user';
    default:
      return 'laptop';
  }
}

type SessionWho = Pick<Session, 'id' | 'member' | 'on_behalf_of' | 'service_account'>;

/**
 * Whose a session is, on every board: its person, else the person a service account acts for, else the service
 * account itself. A board files the session under that key.
 */
export function personKey(session: SessionWho): string {
  return session.member?.id ?? session.on_behalf_of?.id ?? `sa:${session.service_account ?? session.id}`;
}

/**
 * One agent: one host for one person on one device or connector, whatever its number of sessions (R46.9). A session
 * the server sends with no agent id counts by that host, person and device, never once per session.
 */
export function agentKey(session: SessionWho & Pick<Session, 'host_kind' | 'device'> & {readonly agent?: Session['agent'] | null}): string {
  return session.agent?.id ?? `${personKey(session)}|${session.host_kind}|${session.device.id ?? session.device.name}`;
}

/**
 * "Service account for Lea Park": the mark of a row a service account runs for a person, filed under that person. A
 * delegated token's session carries the person as its member too, so the mark follows the service account and whom
 * it acts for, never a missing member.
 */
export function serviceAccountFor(session: SessionWho): string | null {
  return session.service_account && session.on_behalf_of ? `Service account for ${session.on_behalf_of.display_name}` : null;
}

