import type {AgentRef, DeviceRef} from '../api';

const HOSTS: Record<string, string> = {
  claude_code: 'Claude Code',
  codex: 'Codex',
  claude: 'Claude',
  claude_ai: 'Claude',
  claude_desktop: 'Claude',
  chatgpt: 'ChatGPT',
  cursor: 'Cursor',
  cli: 'baton CLI',
  console: 'the console',
  sdk: 'baton SDK',
};

/** The name people know an agent by: its label, or its host's product name ("claude_code" → "Claude Code"). */
export function agentName(agent: Pick<AgentRef, 'host_kind' | 'label'> | null | undefined): string {
  if (!agent) return 'an agent';
  if (agent.label) return agent.label;
  return HOSTS[agent.host_kind] ?? agent.host_kind.replace(/[_-]+/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
}

/** "Claude Code on ana-mbp", "Claude (connector)", "Claude Code on the web (cloud)", "in the console". */
export function agentOnDevice(agent: Pick<AgentRef, 'host_kind' | 'label'> | null | undefined, device: DeviceRef | null | undefined): string {
  const name = agentName(agent);
  switch (device?.kind) {
    case 'connector':
      return `${name} (connector)`;
    case 'cloud':
      return `${name} on the web (cloud)`;
    case 'web_console':
      return 'in the console';
    case 'local':
      return `${name} on ${device.name}`;
    default:
      return name;
  }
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
