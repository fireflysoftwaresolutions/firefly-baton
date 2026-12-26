import type {Agent, Claim, Device, Handoff, Token} from 'baton-ui';
import {ana, ben, claim, holder, lea, session} from 'baton-ui/testing';
import {agentGroups, agentsContext, agentsOn, connectorToken, everyoneContext, kindWords, nowWords, platformWords, revokeSessionsLine, tokenFact} from './devices-model';

const now = new Date('2026-12-21T09:42:00Z');
const zone = 'Europe/Madrid';
const device = (extra: Partial<Device>): Device => ({id: 'dev_1', member: lea, kind: 'local', name: 'lea-mbp', platform: 'macos', os_version: '15', status: 'active', created_at: '2026-11-02T09:00:00Z', version: 1, ...extra});
const token = (extra: Partial<Token>): Token => ({id: 'tok_1', kind: 'connector', scopes: ['read'], device: 'dev_c', created_at: '2026-12-01T09:00:00Z', expires_at: '2027-01-20T09:42:00Z', ...extra});

describe('devices model', () => {
  it('writes platforms and the kind of a device in words', () => {
    expect(platformWords(device({}))).toBe('macOS 15');
    expect(platformWords(device({kind: 'connector', connector_host: 'claude.ai'}))).toBe('claude.ai');
    expect(kindWords(device({}), null, now, zone)).toBe('macOS 15');
    expect(kindWords(device({kind: 'cloud', platform: 'cloud', os_version: null}), null, now, zone)).toBe('Cloud environment');
    expect(kindWords(device({kind: 'connector'}), {kind: 'oauth'}, now, zone)).toBe('In your chats, signed in through Claude');
    expect(kindWords(device({kind: 'connector'}), {kind: 'token', ends: new Date('2027-01-20T09:42:00Z'), state: 'ok'}, now, zone)).toBe('In your chats, token until Jan 20');
  });

  it('says what runs on a device now, by the liveliest session, and when it last worked', () => {
    const on = (state: 'active' | 'idle' | 'stale' | 'ended') => session({id: state, state});
    expect(nowWords(device({}), [on('active'), on('idle')], now, zone)).toEqual({state: 'active', text: '2 live sessions', warn: false});
    expect(nowWords(device({}), [on('idle')], now, zone)).toEqual({state: 'idle', text: '1 idle session', warn: false});
    expect(nowWords(device({}), [on('stale')], now, zone)).toEqual({state: 'stale', text: '1 stale session', warn: true});
    expect(nowWords(device({last_seen_at: '2026-12-18T15:00:00Z'}), [on('ended')], now, zone)).toEqual({state: null, text: 'Last session Dec 18', warn: false});
    expect(nowWords(device({kind: 'connector', last_seen_at: null}), [], now, zone)).toEqual({state: null, text: 'No call yet', warn: false});
  });

  it('names the agents that worked on a device, once each', () => {
    const claude = {id: 'agt_1', host_kind: 'claude-code', label: 'Claude Code'};
    expect(agentsOn([session({id: 'a', agent: claude}), session({id: 'b', agent: claude}), session({id: 'c', agent: {id: 'agt_2', host_kind: 'codex', label: 'Codex'}})])).toEqual(['Claude Code', 'Codex']);
    expect(agentsOn([])).toEqual([]);
    // The reader herself in a terminal (host_kind direct) is no agent that ran there (D726).
    expect(agentsOn([session({id: 'a', agent: claude}), session({id: 'd', agent: {id: 'agt_direct', host_kind: 'direct', label: ''}, host_kind: 'direct'})])).toEqual(['Claude Code']);
  });

  describe('the agents that act for the reader, grouped by where each runs (R46.9, AC-433)', () => {
    const mbp = device({id: 'dev_lea_mbp', name: 'lea-mbp'});
    const studio = device({id: 'dev_lea_studio', name: 'lea-studio', last_seen_at: '2026-12-18T15:00:00Z'});
    const chats = device({id: 'dev_claude_lea', kind: 'connector', name: 'Claude', platform: 'connector', os_version: null, connector_host: 'claude.ai', created_at: '2026-12-20T09:00:00Z'});
    const agent = (id: string, host_kind: string, label: string, on: Device, capabilities: string[] = []): Agent => ({id, member: lea, host_kind, label, device: {id: on.id, name: on.name, kind: on.kind}, capabilities, version: 1});
    const cowork = agent('agt_cowork', 'mcp:claude-ai', 'Claude Cowork', chats, ['writing', 'review']);
    const code = agent('agt_code', 'claude-code', 'Claude Code', mbp, ['code', 'writing', 'review']);
    const live = (id: string, of: Agent, on: Device, state: 'active' | 'idle' | 'stale' | 'ended' = 'active') => session({id, member: lea, agent: {id: of.id, host_kind: of.host_kind, label: of.label}, device: {id: on.id, name: on.name, kind: on.kind}, state});
    // Claude Cowork runs in two chat apps at once: one agent; lea-studio has run only Lea's own CLI.
    const groups = agentGroups([studio, mbp, chats], [code, cowork], [live('s1', cowork, chats), live('s2', cowork, chats), live('s3', code, mbp)], 'mem_lea', now, zone);

    it('lists the chats first, then each computer by name, and keeps a computer with no agent as its own group', () => {
      expect(groups.map((group) => [group.heading, group.agents.map((row) => row.name), group.empty])).toEqual([
        ['In your chats', ['Claude Cowork'], null],
        ['lea-mbp · macOS 15', ['Claude Code'], null],
        ['lea-studio · macOS 15', [], 'No agent has run here. Your own baton commands ran here last on Dec 18.'],
      ]);
      // Under the Now column, and after its label on a phone, the state reads Working: "Now: Working".
      expect(groups[0].agents[0]).toMatchObject({canDo: 'Writing and review', now: {working: true, text: 'Working'}});
    });

    it('counts the agents it lists, chats first, and how many work now; a device with no agent counts none', () => {
      expect(agentsContext(groups)).toBe('2 agents act for you: 1 in your chats and 1 on your computer; 2 are working now');
      const onStudio = agent('agt_studio', 'claude-code', 'Claude Code', studio);
      const three = agentGroups([studio, mbp, chats], [code, cowork, onStudio], [live('s1', cowork, chats), live('s3', code, mbp), live('s4', onStudio, studio)], 'mem_lea', now, zone);
      expect(agentsContext(three)).toBe('3 agents act for you: 1 in your chats and 2 on your computers; 3 are working now');
      const codex = agent('agt_codex', 'codex', 'Codex', mbp);
      expect(agentsContext(agentGroups([mbp], [code, codex], [live('s5', code, mbp, 'ended')], 'mem_lea', now, zone))).toBe('2 agents act for you: 2 on your computer; none is working now');
      expect(agentsContext(agentGroups([studio, chats], [], [], 'mem_lea', now, zone))).toBe('No agent acts for you yet');
    });

    it('lists no agent for the reader herself in a terminal or the console (host_kind direct, D726)', () => {
      const direct = agent('agt_direct', 'direct', '', mbp);
      const withDirect = agentGroups([mbp], [code, direct], [live('s3', code, mbp), live('s7', direct, mbp)], 'mem_lea', now, zone);
      expect(withDirect.map((group) => [group.heading, group.agents.map((row) => row.name)])).toEqual([['lea-mbp · macOS 15', ['Claude Code']]]);
      expect(agentsContext(withDirect)).toBe('1 agent acts for you: 1 on your computer; 1 is working now');
    });

    it('says when an agent last worked, and that a connector no chat has called yet holds no agent (EC-151)', () => {
      const ended = agentGroups([mbp], [code], [{...live('s6', code, mbp, 'ended'), last_seen_at: '2026-12-18T10:00:00Z'}], 'mem_lea', now, zone);
      expect(ended[0].agents[0].now).toEqual({working: false, text: 'Last worked Dec 18'});
      const waiting = agentGroups([chats], [], [], 'mem_lea', now, zone);
      expect(waiting.map((group) => [group.heading, group.empty])).toEqual([['In your chats', 'Signed in Dec 20. No chat has called baton yet: ask Claude “what is on the baton board?”']]);
    });

    it('places an agent by its sessions’ device when the server does not name its device yet', () => {
      const unplaced = {...code, device: undefined};
      expect(agentGroups([mbp], [unplaced], [live('s7', code, mbp)], 'mem_lea', now, zone)[0].agents.map((row) => row.name)).toEqual(['Claude Code']);
    });

    it('lists and counts an agent with no known place in its own last group, so none is hidden (D597)', () => {
      // No device named, and none of its sessions among the rows read: it still acts for Lea.
      const codex = {...agent('agt_codex', 'codex', 'Codex', mbp), device: undefined};
      const placed = agentGroups([mbp, chats], [code, cowork, codex], [live('s1', cowork, chats), live('s3', code, mbp)], 'mem_lea', now, zone);
      expect(placed.map((group) => [group.heading, group.devices.length, group.agents.map((row) => row.name)])).toEqual([
        ['In your chats', 1, ['Claude Cowork']],
        ['lea-mbp · macOS 15', 1, ['Claude Code']],
        ['Place not known yet', 0, ['Codex']],
      ]);
      expect(agentsContext(placed)).toBe('3 agents act for you: 1 in your chats, 1 on your computer and 1 with no known place; 2 are working now');
    });

    // AC-464: an agent of an unlisted device is counted, never hidden
    it('counts an agent whose device the page does not list under Place not known yet: revoked, inactive or past the read (D616)', () => {
      const old = device({id: 'dev_old', name: 'old-mbp', status: 'revoked'});
      const onOld = agent('agt_old', 'claude-code', 'Claude Code', old);
      const unlisted = agent('agt_far', 'codex', 'Codex', device({id: 'dev_far', name: 'far-away'}));
      const groups = agentGroups([mbp, old], [code, onOld, unlisted], [live('s3', code, mbp)], 'mem_lea', now, zone);
      expect(groups.map((group) => [group.heading, group.agents.map((row) => row.name)])).toEqual([
        ['lea-mbp · macOS 15', ['Claude Code']],
        ['Place not known yet', ['Claude Code', 'Codex']],
      ]);
      expect(agentsContext(groups)).toBe('3 agents act for you: 1 on your computer and 2 with no known place; 1 is working now');
    });

    it('says nothing of now when the sessions could not be read, and leaves the working part out of the count', () => {
      const unread = agentGroups([mbp, chats], [code, {...cowork, device: undefined}], null, 'mem_lea', now, zone);
      expect(unread.map((group) => [group.heading, group.agents.map((row) => [row.name, row.now.text])])).toEqual([
        ['In your chats', []],
        ['lea-mbp · macOS 15', [['Claude Code', 'Not known']]],
        ['Place not known yet', [['Claude Cowork', 'Not known']]],
      ]);
      expect(agentsContext(unread)).toBe('2 agents act for you: 1 on your computer and 1 with no known place');
    });

    it('names a chat agent with no known place by its app, as its label is empty until its person names it (D284)', () => {
      const unnamed = {...agent('agt_chat', 'mcp:claude-ai', '', chats), device: undefined};
      const unplaced = agentGroups([mbp], [unnamed], null, 'mem_lea', now, zone).find((group) => group.key === 'unplaced');
      expect(unplaced?.agents.map((row) => row.name)).toEqual(['Claude in claude.ai']);
    });
  });

  it('answers what the organization has', () => {
    const connector = device({id: 'c', kind: 'connector', name: 'Claude'});
    expect(everyoneContext('Acme', [device({}), connector, device({id: 'x', status: 'revoked'})], 1)).toBe('2 devices and connectors in Acme, 1 with live sessions');
  });

  it('says when a token ends and when it was last used', () => {
    expect(tokenFact(token({expires_at: '2027-03-18T09:00:00Z', last_used_at: '2026-12-18T09:00:00Z'}), now, zone)).toBe('Ends Mar 18; last used Dec 18');
    expect(tokenFact(token({expires_at: '2027-03-18T09:00:00Z', last_used_at: null}), now, zone)).toBe('Ends Mar 18; never used');
  });

  it('tells a connector that signed in through Claude from one with a token that ends', () => {
    expect(connectorToken([], now)).toEqual({kind: 'oauth'});
    expect(connectorToken([token({})], now)).toEqual({kind: 'token', ends: new Date('2027-01-20T09:42:00Z'), state: 'ok'});
    expect(connectorToken([token({expires_at: '2026-12-26T09:42:00Z'})], now)).toMatchObject({state: 'soon'});
    expect(connectorToken([token({expires_at: '2026-12-20T09:42:00Z'})], now)).toMatchObject({state: 'expired'});
    expect(connectorToken([token({revoked_at: '2026-12-20T09:00:00Z'})], now)).toEqual({kind: 'oauth'});
  });

  it('computes what revoking a device does to its sessions (F6, C13)', () => {
    expect(revokeSessionsLine([], 'mem_lea')).toBe('No session runs on it now, so no claim is released.');
    const handoff = {sender: {member: ana}, receiver: {kind: 'member', member: lea}} as unknown as Handoff;
    const carried = [claim({id: 'a', carried_by: 'hof_1'}), claim({id: 'b', carried_by: 'hof_1', resource: {kind: 'path', patterns: ['docs/refunds.md'], branches: '**'}})];
    expect(revokeSessionsLine([{session: session({}), claims: carried, queues: new Map(), handoffs: new Map([['hof_1', handoff]])}], 'mem_lea')).toBe(
      'Its 1 live session ends. src/api/** and docs/refunds.md stay in Ana’s handoff to you.',
    );
    const waiter = claim({id: 'w', state: 'waiting', queue_position: 1, holder: holder(ben), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});
    expect(revokeSessionsLine([{session: session({}), claims: [claim({})], queues: new Map([['clm_1', [waiter]]]), handoffs: new Map()}, {session: session({id: 's2'}), claims: [], queues: new Map(), handoffs: new Map()}], null)).toBe(
      'Its 2 live sessions end. src/api/** is released, and Ben Okafor, 1st waiting, gets src/api/users.py.',
    );
  });

  it('names a section, then its document, and a partition, then its dataset, in what revoking does', () => {
    const handoff = {sender: {member: ana}, receiver: {kind: 'member', member: lea}} as unknown as Handoff;
    const fees: Claim['resource'] = {kind: 'doc_part', document: 'EU fee report.docx', part: {scheme: 'heading', path: ['3 Fees by country']}, branches: '**'};
    const orders: Claim['resource'] = {kind: 'dataset', dataset: {namespace: 'sales', name: 'orders', partition: [{key: 'region', value: 'eu'}]}, branches: '**'};
    const carried = claim({id: 'a', carried_by: 'hof_1', resource: fees});
    expect(revokeSessionsLine([{session: session({}), claims: [carried], queues: new Map(), handoffs: new Map([['hof_1', handoff]])}], 'mem_lea')).toBe(
      'Its 1 live session ends. 3 Fees by country in EU fee report.docx stays in Ana’s handoff to you.',
    );
    const waiter = claim({id: 'w', state: 'waiting', queue_position: 1, holder: holder(ben), resource: fees});
    expect(revokeSessionsLine([{session: session({}), claims: [claim({resource: orders})], queues: new Map([['clm_1', [waiter]]]), handoffs: new Map()}], null)).toBe(
      'Its 1 live session ends. region=eu in sales.orders is released, and Ben Okafor, 1st waiting, gets 3 Fees by country in EU fee report.docx.',
    );
  });

  it('names the parts of one document, and the partitions of one dataset, once under it in what revoking does', () => {
    const handoff = {sender: {member: ana}, receiver: {kind: 'member', member: lea}} as unknown as Handoff;
    const section = (title: string): Claim['resource'] => ({kind: 'doc_part', document: 'EU fee report.docx', part: {scheme: 'heading', path: [title]}, branches: '**'});
    const region = (value: string): Claim['resource'] => ({kind: 'dataset', dataset: {namespace: 'sales', name: 'orders', partition: [{key: 'region', value}]}, branches: '**'});
    const carried = ['2 Market size', '3 Fees by country'].map((title) => claim({id: title, carried_by: 'hof_1', resource: section(title)}));
    const released = ['eu', 'us'].map((value) => claim({id: value, resource: region(value)}));
    expect(revokeSessionsLine([{session: session({}), claims: [...carried, ...released], queues: new Map(), handoffs: new Map([['hof_1', handoff]])}], 'mem_lea')).toBe(
      'Its 1 live session ends. 2 Market size and 3 Fees by country in EU fee report.docx stay in Ana’s handoff to you. region=eu and region=us in sales.orders are released.',
    );
  });
});
