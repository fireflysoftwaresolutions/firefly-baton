import {session} from '../../../testing/records';
import {canReceive, chatName, defaultDestinations, isCodingSession} from './claim-destinations';
import {claim} from '../../../testing/records';

describe('chatName', () => {
  it('names a chat session by the app it runs in, whatever its agent’s label (AC-434)', () => {
    const cowork = {id: 'agt_lea_cowork', host_kind: 'claude', label: 'Claude Cowork'};
    const chat = (host_detected?: string) => session({id: 's', agent: cowork, host_kind: 'claude', device: {id: 'dev_c', name: 'Claude', kind: 'connector'}, host_detected});
    // Lea's chat agent is labelled Claude Cowork; in claude.ai its session is a claude.ai chat.
    expect(chatName(chat('claude.ai'))).toBe('claude.ai chat');
    expect(chatName(chat('Claude Cowork'))).toBe('Cowork session');
    // Without the app, the label says what it is.
    expect(chatName(chat())).toBe('Cowork session');
    expect(chatName(session({id: 't', agent: {id: 'agt_a', host_kind: 'claude', label: 'Claude'}, host_kind: 'claude', device: {id: 'dev_c', name: 'Claude', kind: 'connector'}}))).toBe('Claude chat');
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
