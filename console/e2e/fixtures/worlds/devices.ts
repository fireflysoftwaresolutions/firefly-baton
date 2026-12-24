import type {Device, Token} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, ref, type Person} from '../world.ts';

const device = (id: string, name: string, owner: Person, extra: Partial<Device> = {}): Device => ({
  id,
  member: ref(owner),
  kind: 'local',
  name,
  platform: 'macos',
  os_version: '15',
  status: 'active',
  created_at: '2026-11-02T09:00:00Z',
  last_seen_at: at(-1),
  version: 1,
  ...extra,
});

/**
 * Devices at the moment: 7 machines and 5 connectors, each person's own (R46.9); their ids match DEVICES in world.ts.
 * lea-studio and ana-studio have run only their owners' own CLI, so no agent runs on them.
 */
export function buildDevices(): Device[] {
  return [
    device('dev_lea_mbp', 'lea-mbp', 'lea'),
    device('dev_lea_studio', 'lea-studio', 'lea', {last_seen_at: '2026-12-18T16:00:00Z'}),
    device('dev_claude_lea', 'Claude', 'lea', {kind: 'connector', platform: 'connector', os_version: null, connector_host: 'claude.ai', created_at: '2026-12-20T09:00:00Z'}),
    device('dev_ana_mbp', 'ana-mbp', 'ana'),
    device('dev_ana_studio', 'ana-studio', 'ana', {last_seen_at: '2026-12-18T12:00:00Z'}),
    device('dev_claude_ana', 'Claude', 'ana', {kind: 'connector', platform: 'connector', os_version: null, connector_host: 'claude.ai', created_at: '2026-12-17T09:00:00Z'}),
    device('dev_ben_xps', 'ben-xps', 'ben', {platform: 'windows', os_version: '11'}),
    device('dev_claude_ben', 'Claude', 'ben', {kind: 'connector', platform: 'connector', os_version: null, connector_host: 'Claude Desktop', created_at: '2026-12-15T09:00:00Z'}),
    device('dev_chatgpt_ben', 'ChatGPT', 'ben', {kind: 'connector', platform: 'connector', os_version: null, connector_host: 'chatgpt.com', created_at: '2026-12-16T09:00:00Z'}),
    device('dev_claude_tom', 'Claude', 'tom', {kind: 'connector', platform: 'connector', os_version: null, connector_host: 'claude.ai', created_at: '2026-12-19T09:00:00Z', last_seen_at: at(-13)}),
    device('dev_cara_web', 'cara-web', 'cara', {kind: 'cloud', platform: 'cloud', os_version: null}),
    device('dev_omar_mbp', 'omar-mbp', 'omar', {last_seen_at: '2026-12-19T09:00:00Z'}),
  ];
}

export function buildTokens(): Token[] {
  const token = (id: string, deviceId: string, kind: Token['kind'], scopes: Token['scopes'], days: number): Token => ({
    id,
    kind,
    scopes,
    device: deviceId,
    created_at: '2026-12-01T09:00:00Z',
    expires_at: at(days * 24 * 60),
    last_used_at: at(-2),
  });
  return [
    token('tok_lea_mbp', 'dev_lea_mbp', 'device', ['read', 'claims', 'work', 'plans', 'ledger', 'handoffs', 'inbox'], 80),
    token('tok_lea_studio', 'dev_lea_studio', 'device', ['read', 'claims', 'work'], 70),
    token('tok_ana_mbp', 'dev_ana_mbp', 'device', ['read', 'claims', 'work', 'handoffs', 'inbox'], 80),
    token('tok_ana_studio', 'dev_ana_studio', 'device', ['read', 'claims'], 60),
    token('tok_ana_studio2', 'dev_ana_studio', 'session', ['read', 'claims'], 1),
    token('tok_ben_xps', 'dev_ben_xps', 'device', ['read', 'claims', 'work'], 80),
    token('tok_ben_claude', 'dev_claude_ben', 'connector', ['read', 'claims', 'handoffs', 'inbox'], 5),
    token('tok_ben_chatgpt', 'dev_chatgpt_ben', 'connector', ['read', 'claims', 'work'], 5),
  ];
}
