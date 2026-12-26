import {session} from '../../../testing/records';
import {canReceive, chatName, defaultDestinations, isCodingSession} from './claim-destinations';
import {claim} from '../../../testing/records';

describe('chatName', () => {
  const cowork = {id: 'agt_lea_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'};
  const connector = {id: 'dev_c', name: 'Claude', kind: 'connector'} as const;

  it('names a chat through the Claude connector a Claude chat by its surface, whatever its label or detected host (D1039)', () => {
    // claude.ai, Claude Desktop's chat and Cowork share one connector, so the server names each claude.ai; Lea's agent
    // is labelled Claude Cowork, and the host baton detected says how it was detected, never the app.
    const chat = (host_detected: string) => session({id: 's', agent: cowork, host_kind: 'mcp:claude-ai', device: connector, host_detected, surface: 'claude.ai'});
    expect(['declared', 'Claude Cowork', 'claude.ai'].map((detected) => chatName(chat(detected)))).toEqual(['Claude chat', 'Claude chat', 'Claude chat']);
    expect(chatName(session({id: 'd', agent: cowork, host_kind: 'mcp:claude-ai', device: connector, surface: 'Claude Desktop'}))).toBe('Claude chat');
  });

  it('names another chat app’s session by its surface, and a session without one by its agent’s product, never Cowork', () => {
    expect(chatName(session({id: 'g', agent: {id: 'agt_g', host_kind: 'mcp:chatgpt', label: 'Research GPT'}, host_kind: 'mcp:chatgpt', device: connector, surface: 'ChatGPT'}))).toBe('ChatGPT chat');
    expect(chatName(session({id: 'o', agent: cowork, host_kind: 'mcp:claude-ai', device: connector, host_detected: 'Claude Cowork'}))).toBe('Claude chat');
  });
});

describe('the person herself as a session (host_kind direct, D726)', () => {
  const direct = {id: 'agt_ana_direct', host_kind: 'direct', label: ''};
  // Ana in a terminal on ana-mbp, outside any agent, and her console sign-in.
  const terminal = session({id: 'ses_terminal', agent: {...direct, device: {id: 'dev_1', name: 'ana-mbp', kind: 'local'}}, host_kind: 'direct', liveness: 'calls', hooks_state: 'none'});
  const signIn = session({id: 'ses_console', agent: direct, host_kind: 'direct', device: {id: null, name: 'web console', kind: 'web_console'}, project: null, claims_held: 0});

  it('never receives claims, as the server gives a direct session none by default', () => {
    expect([terminal, signIn].map(canReceive)).toEqual([false, false]);
    expect(isCodingSession(terminal)).toBe(false);
    const code = session({id: 'ses_code', started_at: '2026-12-21T08:00:00Z'});
    const held = claim({id: 'clm_api', resource: {kind: 'path', patterns: ['src/api/**'], branches: '**'}, project: 'prj_payments'});
    expect(defaultDestinations([held], [terminal, signIn, code]).map((one) => one.session?.id ?? null)).toEqual(['ses_code']);
  });
});
