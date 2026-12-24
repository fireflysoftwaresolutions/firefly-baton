import {session} from '../../../testing';
import type {AgentRef} from '../api';
import {actingWords, agentKey, agentListName, agentOnDevice, isDirect, personKey, serviceAccountFor, sessionTitle} from './agents';

const on = (kind: 'local' | 'cloud' | 'connector', name: string) => ({id: `dev_${name}`, name, kind});

describe('agent names', () => {
  it('names an agent by its own label and where it runs, the same on every list (R46.9, AC-434)', () => {
    const agent = (host_kind: string, label: string, device?: AgentRef['device']): AgentRef => ({id: 'agt_1', host_kind, label, device});
    expect(agentListName(agent('claude_code', 'Claude Code', on('local', 'lea-mbp')))).toBe('Claude Code on lea-mbp');
    expect(agentListName(agent('claude_code', 'Claude Code', on('cloud', 'cara-web')))).toBe('Claude Code on the web');
    // A chat agent by its label, or by its app when its label is only the product's name (D284).
    expect(agentListName(agent('claude', 'Claude Cowork', on('connector', 'Claude')))).toBe('Claude Cowork');
    expect(agentListName(agent('claude', 'Claude', on('connector', 'Claude')))).toBe('Claude in claude.ai');
    expect(agentListName(agent('claude', '', on('connector', 'Claude')))).toBe('Claude in claude.ai');
    // A server from before Agent.device: a chat host still reads as a chat agent, others by their label.
    expect(agentListName(agent('claude', 'Claude'))).toBe('Claude in claude.ai');
    expect(agentListName(agent('codex', 'Codex'))).toBe('Codex');
    // The device given beside the agent stands in for one the agent does not carry.
    expect(agentListName(agent('codex', 'Codex'), on('local', 'ben-xps'))).toBe('Codex on ben-xps');
  });
});

describe('one agent and one person, on every board (R46.9)', () => {
  const lea = {id: 'mem_lea', display_name: 'Lea Park'};
  const ci = {id: 'dev_ci', name: 'ci-runner', kind: 'local' as const};
  // A service account's sessions acting for Lea, with no agent id from the server. A delegated token's session carries
  // the person as its member, beside the service account and whom it acts for, as the server sends it.
  const forLea = (id: string) => session({id, member: lea, service_account: 'sva_forge', on_behalf_of: lea, agent: undefined as unknown as AgentRef, host_kind: 'codex', device: ci});

  it('counts the sessions of one host on one device for one person as one agent, also with no agent id', () => {
    expect(agentKey(forLea('ses_1'))).toBe(agentKey(forLea('ses_2')));
    expect(agentKey(forLea('ses_1'))).not.toBe(agentKey({...forLea('ses_3'), device: {id: 'dev_other', name: 'other', kind: 'local'}}));
    expect(agentKey(session({id: 'ses_4', agent: {id: 'agt_code', host_kind: 'claude_code', label: 'Claude Code'}}))).toBe('agt_code');
  });

  it('files a session under its person, a service account’s under the person it acts for, and marks that row', () => {
    expect(personKey(forLea('ses_1'))).toBe('mem_lea');
    expect(personKey(session({id: 'ses_5', member: null, service_account: 'sva_forge', on_behalf_of: null}))).toBe('sa:sva_forge');
    expect(serviceAccountFor(forLea('ses_1'))).toBe('Service account for Lea Park');
    // Also from a server that sends no member for it.
    expect(serviceAccountFor({...forLea('ses_7'), member: null})).toBe('Service account for Lea Park');
    // Lea's own session, and a service account acting for nobody, carry no mark.
    expect(serviceAccountFor(session({id: 'ses_6', member: lea}))).toBeNull();
    expect(serviceAccountFor(session({id: 'ses_8', member: null, service_account: 'sva_forge', on_behalf_of: null}))).toBeNull();
  });

  it('names a cloud agent the same in a line as in a list (AC-434)', () => {
    const agent = {id: 'agt_web', host_kind: 'claude_code', label: 'Claude Code'};
    const web = {id: 'dev_web', name: 'cara-web', kind: 'cloud' as const};
    expect(agentOnDevice(agent, web)).toBe(agentListName({...agent, device: web}));
  });
});

describe('the person herself, never an agent (host_kind direct, D726)', () => {
  // A console sign-in's direct record carries no device; its session runs in the web console.
  const direct: AgentRef = {id: 'agt_lea_direct', host_kind: 'direct', label: ''};
  const webConsole = {id: null, name: 'web console', kind: 'web_console' as const};
  const leaMbp = on('local', 'lea-mbp');

  it('names a direct record by where its person works: in the console, or in a terminal on her computer', () => {
    expect(agentOnDevice(direct, webConsole)).toBe('in the console');
    expect(agentOnDevice(direct, null)).toBe('in the console');
    expect(agentOnDevice(direct, leaMbp)).toBe('in a terminal on lea-mbp');
    expect(agentListName(direct)).toBe('in the console');
    expect(agentListName({...direct, device: leaMbp})).toBe('in a terminal on lea-mbp');
  });

  it('says who acts after a person’s name: “with” her agent, or where she works herself', () => {
    const code: AgentRef = {id: 'agt_code', host_kind: 'claude_code', label: 'Claude Code'};
    expect(actingWords(code, leaMbp)).toBe('with Claude Code on lea-mbp');
    expect(actingWords(direct, leaMbp)).toBe('in a terminal on lea-mbp');
    expect(actingWords(direct, webConsole)).toBe('in the console');
    // A write in the console from before the direct record: the web console alone.
    expect(actingWords(null, webConsole)).toBe('in the console');
  });

  it('titles a session by its agent and where it runs, or by its person and where she works herself', () => {
    expect(sessionTitle(session({agent: {id: 'agt_code', host_kind: 'claude_code', label: 'Claude Code'}, device: {id: 'dev_1', name: 'ana-mbp', kind: 'local'}}))).toBe('Claude Code on ana-mbp');
    expect(sessionTitle(session({agent: direct, host_kind: 'direct', device: webConsole, project: null}))).toBe('Ana Ruiz in the console');
    expect(sessionTitle(session({agent: {...direct, device: leaMbp}, host_kind: 'direct', device: leaMbp}))).toBe('Ana Ruiz in a terminal on lea-mbp');
  });

  it('tells a direct record from an agent', () => {
    expect(isDirect(direct)).toBe(true);
    const code: AgentRef = {id: 'agt_code', host_kind: 'claude_code', label: 'Claude Code'};
    expect(isDirect(code)).toBe(false);
    expect(isDirect(null)).toBe(false);
  });
});
