import type {Agent, AgentRef, DeviceRef, Lane, WhoReport} from 'baton-ui';
import {ana, ben, claim, holder, lea, session} from 'baton-ui/testing';
import type {Project} from 'baton-ui';
import {
  acrossContext,
  acrossRows,
  boardChange,
  boardContext,
  changeSummary,
  claimOrder,
  doingLink,
  endedLine,
  groupByPerson,
  lastSeen,
  liveRows,
  personMeta,
  readerHasAgent,
  rowName,
  readerWait,
  sessionDoing,
  sessionPlace,
  sharedHolders,
  subAgentLines,
} from './live-model';

const anaMbp: DeviceRef = {id: 'dev_ana_mbp', name: 'ana-mbp', kind: 'local', platform: 'macOS 15'};
const anaChats: DeviceRef = {id: 'dev_ana_claude', name: 'Claude', kind: 'connector', platform: 'claude.ai'};
const agentOf = (id: string, host_kind: string, label: string): AgentRef => ({id, host_kind, label});
const anaCode = agentOf('agt_ana_code', 'claude-code', 'Claude Code');
const anaSession = session({id: 'ses_ana', member: ana, agent: anaCode, device: anaMbp});
const anaCodex = session({id: 'ses_ana2', member: ana, agent: agentOf('agt_ana_codex', 'codex', 'Codex'), host_kind: 'codex', device: anaMbp, started_at: '2026-12-21T09:02:00Z', state: 'idle', claims_held: 0});
const benSession = session({id: 'ses_ben', member: ben, agent: agentOf('agt_ben_codex', 'codex', 'Codex'), device: {id: 'dev_2', name: 'ben-xps', kind: 'local'}});
const leaSession = session({id: 'ses_lea', member: lea, agent: agentOf('agt_lea_code', 'claude-code', 'Claude Code'), device: {id: 'dev_lea_mbp', name: 'lea-mbp', kind: 'local'}, state: 'stale'});
const anaHolds = claim({id: 'clm_ana', holder: holder(ana, {session: {id: 'ses_ana', host_kind: 'claude-code', started_at: '2026-12-21T08:58:00Z', state: 'active'}})});
const benWaits = claim({id: 'clm_ben', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, holder: holder(ben), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});

const report: WhoReport = {
  generated_at: '2026-12-21T09:42:05Z',
  sessions: [
    {session: benSession, step: 'Waiting for src/api/users.py', claims: [benWaits]},
    {session: anaSession, step: 'Write tests', run_step: {run: {id: 'run_refunds', goal: {text: 'Refunds split', author: ana}}, id: 'stp_3', number: 3, name: 'Write tests', of: 5, more: 0}, claims: [anaHolds]},
    {session: anaCodex, step: null, claims: []},
    {session: leaSession, step: null, claims: []},
    {session: session({id: 'ses_old', state: 'ended'}), step: null, claims: []},
  ],
};

describe('board model', () => {
  const rows = liveRows(report);
  const people = groupByPerson(rows, 'mem_lea', () => 'Payments');

  it('lists live sessions only, one group per person, with the step each session runs', () => {
    expect(rows.map((row) => row.session.id)).toEqual(['ses_ben', 'ses_ana', 'ses_ana2', 'ses_lea']);
    expect(people.map((person) => [person.name, person.rows.map((row) => row.session.id)])).toEqual([
      ['Lea Park', ['ses_lea']],
      ['Ana Ruiz', ['ses_ana', 'ses_ana2']],
      ['Ben Okafor', ['ses_ben']],
    ]);
    expect(rows.map((row) => row.runStep?.number ?? null)).toEqual([null, 3, null, null]);
  });

  it('puts the reader’s own person first (D526), then people in someone’s way, then sorts by name, never by activity', () => {
    expect(people.map((person) => [person.isReader, person.inTheWay])).toEqual([
      [true, false],
      [false, true],
      [false, true],
    ]);
  });

  it('tallies sessions and claims, and says waiting', () => {
    expect(people.map((person) => person.tally)).toEqual(['1 session · no claims', '2 sessions · 1 claim', '1 session · waiting']);
    expect(people[0].isReader).toBe(true);
  });

  it('says what the board counts in one line, now, filtered, empty and in the past', () => {
    expect(boardContext({rows, people, scope: 'EU fee launch', filtered: false})).toBe('3 people and 4 agents in EU fee launch');
    expect(boardContext({rows, people, scope: 'EU fee launch', filtered: false, wait: 'Ben waits for 3 Fees by country'})).toBe('3 people and 4 agents in EU fee launch; Ben waits for 3 Fees by country');
    expect(boardContext({rows, people, scope: 'EU fee launch', filtered: false, past: 'Dec 20, 17:00'})).toBe('At Dec 20, 17:00: 3 people and 4 agents in EU fee launch');
    const anaRows = rows.filter((row) => row.session.member?.id === 'mem_ana');
    expect(boardContext({rows: anaRows, people: groupByPerson(anaRows, null, () => null), scope: 'Payments', filtered: true})).toBe('1 person and 2 agents match the filters in Payments');
    expect(boardContext({rows: [], people: [], scope: 'Payments', filtered: true})).toBe('No sessions match these filters');
    expect(boardContext({rows: [], people: [], scope: 'Payments', filtered: false})).toBe('No one is working in Payments right now');
    expect(boardContext({rows: [], people: [], scope: 'Payments', filtered: false, past: 'Dec 20, 17:00'})).toBe('At Dec 20, 17:00, no one was working in Payments');
  });

  it('lists a person with no live session when claims are parked for them', () => {
    const parked = claim({id: 'clm_p', lease_class: 'parked', holder: holder({id: 'mem_ida', display_name: 'Ida Novak'}, {session: null}), queue_length: 0});
    const withParked = groupByPerson(rows, null, () => 'Payments', [parked, claim({id: 'clm_p2', lease_class: 'parked', holder: holder({id: 'mem_ida', display_name: 'Ida Novak'}, {session: null})})], 'Payments');
    const ida = withParked.find((person) => person.name === 'Ida Novak')!;
    expect(ida.rows).toEqual([]);
    expect(ida.parked.map((one) => one.id)).toEqual(['clm_p', 'clm_p2']);
    expect(ida.tally).toBe('No live session · 2 claims parked for their next session in Payments');
  });

  it('says the reader has an agent while a session of theirs is live or an agent has run for them; a device with no agent counts none', () => {
    const agent = (overrides: Partial<Agent>) => ({id: 'agt_lea_code', member: lea, host_kind: 'claude-code', label: 'Claude Code', version: 1, ...overrides}) as Agent;
    const mine = session({id: 'ses_mine', member: lea});
    expect(readerHasAgent('mem_lea', {sessions: [], agents: []})).toBe(false);
    expect(readerHasAgent('mem_lea', {sessions: [mine], agents: []})).toBe(true);
    // Someone else's session or agent, and an ended session, act for nobody here.
    expect(readerHasAgent('mem_lea', {sessions: [session({id: 'ses_ben', member: ben}), session({id: 'ses_old', member: lea, state: 'ended'})], agents: [agent({member: ben})]})).toBe(false);
    expect(readerHasAgent('mem_lea', {sessions: [], agents: [agent({})]})).toBe(true);
  });

  describe('the person herself (host_kind direct, D726)', () => {
    const direct: AgentRef = {id: 'agt_lea_direct', host_kind: 'direct', label: ''};
    const webConsole: DeviceRef = {id: null, name: 'web console', kind: 'web_console'};
    const leaMbp: DeviceRef = {id: 'dev_lea_mbp', name: 'lea-mbp', kind: 'local'};
    // Listed while they hold a claim: Lea in the console, and Lea in a terminal outside any agent.
    const inConsole = session({id: 'ses_lea_console', member: lea, agent: direct, host_kind: 'direct', device: webConsole, project: null, claims_held: 1});
    const inTerminal = session({id: 'ses_lea_terminal', member: lea, agent: {...direct, device: leaMbp}, host_kind: 'direct', device: leaMbp, claims_held: 1});

    it('counts the person and no agent for a direct session in Live’s line', () => {
      const rows = [anaSession, inConsole, inTerminal].map((one) => ({session: one, step: null, claims: []}));
      expect(boardContext({rows, people: groupByPerson(rows, null, () => null), scope: 'Payments', filtered: false})).toBe('2 people and 1 agent in Payments');
    });

    it('names a direct row by its person and where she works, never as an agent', () => {
      expect(rowName(inConsole)).toEqual({who: 'Lea Park', where: 'in the console', direct: true});
      expect(rowName(inTerminal)).toEqual({who: 'Lea Park', where: 'in a terminal on lea-mbp', direct: true});
      expect(rowName(anaSession)).toEqual({who: 'Claude Code', where: 'on ana-mbp', direct: false});
      expect(rowName(session({id: 'ses_chat', member: ana, agent: agentOf('agt_ana_chat', 'mcp:claude-ai', 'Claude'), host_kind: 'mcp:claude-ai', device: anaChats}))).toEqual({who: 'Claude in claude.ai', where: '', direct: false});
    });

    it('never takes the reader’s own direct session for an agent acting for her', () => {
      expect(readerHasAgent('mem_lea', {sessions: [inConsole, inTerminal], agents: [{...direct, member: lea, version: 1} as Agent]})).toBe(false);
    });
  });

  it('counts each agent once, whatever its number of sessions (R46.9, EC-150)', () => {
    const conversation = (id: string, started: string) => ({session: session({id, member: ana, agent: anaCode, device: anaMbp, started_at: started}), step: null, claims: []});
    const three = [conversation('ses_c1', '2026-12-21T09:00:00Z'), conversation('ses_c2', '2026-12-21T09:05:00Z'), conversation('ses_c3', '2026-12-21T09:10:00Z')];
    expect(boardContext({rows: three, people: groupByPerson(three, null, () => null), scope: 'Payments', filtered: false})).toBe('1 person and 1 agent in Payments');
    const withCodex = [...three, {session: anaCodex, step: null, claims: []}];
    expect(boardContext({rows: withCodex, people: groupByPerson(withCodex, null, () => null), scope: 'Payments', filtered: false})).toBe('1 person and 2 agents in Payments');
  });

  it('lists a person’s chat agent first, then each computer’s agents, with the sessions of one agent together', () => {
    const at = (minutes: number) => `2026-12-21T09:${String(minutes).padStart(2, '0')}:00Z`;
    const chat = session({id: 'ses_chat', member: ana, agent: agentOf('agt_ana_chat', 'mcp:claude-ai', 'Claude'), host_kind: 'mcp:claude-ai', device: anaChats, started_at: at(30), branch: null});
    const codeLate = session({id: 'ses_code_late', member: ana, agent: anaCode, device: anaMbp, started_at: at(20)});
    const codex = session({id: 'ses_codex', member: ana, agent: agentOf('agt_ana_codex', 'codex', 'Codex'), host_kind: 'codex', device: anaMbp, started_at: at(10)});
    const codeEarly = session({id: 'ses_code_early', member: ana, agent: anaCode, device: anaMbp, started_at: at(5)});
    const studio = session({id: 'ses_studio', member: ana, agent: agentOf('agt_ana_studio', 'claude-code', 'Claude Code'), device: {id: 'dev_ana_studio', name: 'ana-studio', kind: 'local'}, started_at: at(1)});
    const rows = [studio, codeLate, codex, chat, codeEarly].map((one) => ({session: one, step: null, claims: []}));
    expect(groupByPerson(rows, null, () => null)[0].rows.map((row) => row.session.id)).toEqual(['ses_chat', 'ses_code_early', 'ses_code_late', 'ses_codex', 'ses_studio']);
  });

  it('names where a session works by its source and part, and a coding session by its repository and branch', () => {
    const inOrders = session({id: 'ses_o', place: {source: {id: 'src_o', kind: 'dataset', name: 'acme-analytics'}, part: {kind: 'dataset', label: 'sales.orders'}}});
    // Plain words for a dataset and its table; code type only for a repository's paths and branches (D266).
    expect(sessionPlace(inOrders)).toEqual({icon: 'database', parts: [{text: 'acme-analytics', key: false}, {text: 'sales.orders', key: false}]});
    const inReport = session({id: 'ses_r', place: {source: {id: 'src_p', kind: 'documents', name: 'Pricing'}, part: {kind: 'document', label: 'EU fee report.docx'}}});
    expect(sessionPlace(inReport)?.parts).toEqual([{text: 'Pricing', key: false}, {text: 'EU fee report.docx', key: false}]);
    expect(sessionPlace(session({id: 'ses_c', branch: 'feat/refunds', project: {id: 'prj', key: 'acme/payments'}}))).toEqual({
      icon: 'folder-git-2',
      parts: [{text: 'acme/payments', key: true}, {text: 'feat/refunds', key: true}],
    });
    expect(sessionPlace(session({id: 'ses_n', branch: null, place: null}))).toBeNull();
  });

  it('names a document source the server knows only by its address by the address’s last part, the whole address its tip', () => {
    const inShare = session({id: 'ses_s', place: {source: {id: 'src_s', kind: 'documents', name: 'https://acme.sharepoint.com/sites/pricing'}, part: {kind: 'document', label: 'EU fee report.docx'}}});
    expect(sessionPlace(inShare)?.parts).toEqual([
      {text: 'pricing', key: false, tip: 'https://acme.sharepoint.com/sites/pricing'},
      {text: 'EU fee report.docx', key: false},
    ]);
  });

  it('names a dataset source known only by its address by its table, the whole address its tip', () => {
    const inWarehouse = session({id: 'ses_w', place: {source: {id: 'src_w', kind: 'dataset', name: 'postgresql://warehouse/sales.orders'}, part: null}});
    expect(sessionPlace(inWarehouse)?.parts).toEqual([{text: 'sales.orders', key: false, tip: 'postgresql://warehouse/sales.orders'}]);
  });

  it('names a git source known only by its address by its repository, without .git, the whole address its tip', () => {
    const inRepository = session({id: 'ses_g', place: {source: {id: 'src_g', kind: 'git', name: 'https://github.com/acme/fee-engine.git'}, part: {kind: 'branch', label: 'feat/eu-fee-caps'}}});
    expect(sessionPlace(inRepository)?.parts).toEqual([
      {text: 'fee-engine', key: true, tip: 'https://github.com/acme/fee-engine.git'},
      {text: 'feat/eu-fee-caps', key: true},
    ]);
  });

  it('says what a session does: its activity, how long it is idle, when a stale one lapses, and the past without countdowns', () => {
    const now = new Date('2026-12-21T09:42:05Z');
    const clock = (at: Date) => at.toISOString().slice(11, 16);
    const active = {session: session({id: 'a', state: 'active', current_activity: {id: 'act', session: 'a', item: 'T-1', title: 'Recompute EU volumes on v13', state: 'running', started_at: '2026-12-21T09:00:00Z'}}), step: null, claims: []};
    expect(sessionDoing(active, now, clock)).toEqual({text: 'Recompute EU volumes on v13', tone: 'plain'});
    const idle = {session: session({id: 'i', state: 'idle', last_seen_at: '2026-12-21T09:24:05Z'}), step: null, claims: []};
    expect(sessionDoing(idle, now, clock)).toEqual({text: 'No activity for 18 min, holds nothing', tone: 'quiet'});
    const staleHold = claim({id: 'c', lease_end: {at: '2026-12-21T09:43:05Z', seconds_remaining: 60}});
    const stale = {session: session({id: 's', state: 'stale', last_seen_at: '2026-12-21T09:33:05Z'}), step: null, claims: [staleHold]};
    expect(sessionDoing(stale, now, clock)).toEqual({text: 'No heartbeat for 9 min; its claim lapses at 09:43', tone: 'warn'});
    expect(sessionDoing(stale, now, clock, 'Dec 20, 17:00')).toEqual({text: 'Stale at Dec 20, 17:00', tone: 'warn'});
  });

  // AC-432 (in part: the console's row): a session that runs no step reads its own activity and names no step.
  it('names a run step only from the step the session runs: its activity, else the step’s name, then its number (R16.24)', () => {
    const now = new Date('2026-12-21T09:42:05Z');
    const clock = (at: Date) => at.toISOString().slice(11, 16);
    const doing = (title: string | null) => session({id: 'd', state: 'active', current_activity: title ? {id: 'act', session: 'd', item: 'RS-1', title, state: 'running', started_at: '2026-12-21T09:00:00Z'} : null});
    const factCheck = {run: {id: 'run_benchmarks', goal: {text: 'EU fee benchmarks', author: ana}}, id: 'stp_6', number: 6, name: 'Fact check', of: 8, more: 0};
    expect(sessionDoing({session: doing('Fact check'), runStep: factCheck, step: 'Fact check', claims: []}, now, clock).text).toBe('Fact check, step 6 of 8');
    expect(sessionDoing({session: doing(null), runStep: factCheck, step: null, claims: []}, now, clock).text).toBe('Fact check, step 6 of 8');
    const paging = {run: {id: 'run_paging', goal: {text: 'Ledger export paging', author: ana}}, id: 'stp_3', number: 3, name: 'Paging', of: 5, more: 1};
    expect(sessionDoing({session: doing('Page the ledger export'), runStep: paging, step: null, claims: []}, now, clock).text).toBe('Page the ledger export, step 3 of 5 and 1 more');
    // Owning the run or a title that mentions a step adds nothing: the title as it is.
    expect(sessionDoing({session: doing('Rechecks DE and FR fees for step 6'), runStep: null, step: null, claims: []}, now, clock).text).toBe('Rechecks DE and FR fees for step 6');
    // A server from before run_step sends no run_step at all: its deprecated words stand in only when there is no activity.
    expect(sessionDoing({session: doing('Recompute EU volumes on v13'), step: 'Fact check', claims: []}, now, clock).text).toBe('Recompute EU volumes on v13');
    expect(sessionDoing({session: doing(null), step: 'Fact check', claims: []}, now, clock).text).toBe('Fact check');
    expect(sessionDoing({session: doing(null), runStep: null, step: null, claims: []}, now, clock).text).toBe('Working');
  });

  it('reads the deprecated step only from a server that sends no run_step: run_step null names no step, the run owner’s included (R16.24, AC-430)', () => {
    const now = new Date('2026-12-21T09:42:05Z');
    const clock = (at: Date) => at.toISOString().slice(11, 16);
    // The run's owner between two activities: the server fills step from the run it owns and says run_step: null.
    const owner = session({id: 'ses_owner', state: 'active', current_activity: null, run: {id: 'run_benchmarks', headline: 'EU fee benchmarks'}});
    const [current] = liveRows({generated_at: '2026-12-21T09:42:05Z', sessions: [{session: owner, step: '6. Fact check', run_step: null, claims: []}]});
    expect(sessionDoing(current, now, clock).text).toBe('Working');
    const [older] = liveRows({generated_at: '2026-12-21T09:42:05Z', sessions: [{session: owner, step: 'Fact check', claims: []}]});
    expect(sessionDoing(older, now, clock).text).toBe('Fact check');
  });

  it('opens the step a session runs in its run, and else the run the session owns', () => {
    const runStep = {run: {id: 'run_benchmarks', goal: {text: 'EU fee benchmarks', author: ana}}, id: 'stp_6', number: 6, name: 'Fact check', of: 8, more: 0};
    expect(doingLink({session: session({id: 'a', run: {id: 'run_owned', headline: 'EU fee benchmarks'}}), runStep, step: null, claims: []})).toEqual({path: ['/runs', 'run_benchmarks'], query: {step: '6'}});
    expect(doingLink({session: session({id: 'b', run: {id: 'run_owned', headline: 'EU fee benchmarks'}}), runStep: null, step: null, claims: []})).toEqual({path: ['/runs', 'run_owned'], query: null});
    expect(doingLink({session: session({id: 'c', run: null}), runStep: null, step: null, claims: []})).toBeNull();
  });

  it('shows when a session was last seen: relative while active, the time once it went quiet', () => {
    const now = new Date('2026-12-21T09:42:05Z');
    const clock = (at: Date) => at.toISOString().slice(11, 16);
    expect(lastSeen(session({id: 'a', state: 'active', last_seen_at: '2026-12-21T09:42:01Z'}), now, clock)).toBe('now');
    expect(lastSeen(session({id: 'b', state: 'active', last_seen_at: '2026-12-21T09:41:00Z'}), now, clock)).toBe('1 min');
    expect(lastSeen(session({id: 'c', state: 'idle', last_seen_at: '2026-12-21T09:24:05Z'}), now, clock)).toBe('09:24');
  });

  it('writes a person’s card meta from their team and what they do, and orders a row’s claims', () => {
    expect(personMeta({name: 'Payments', lead: false}, ['data', 'software'])).toBe('Payments team, data analysis');
    expect(personMeta({name: 'Payments', lead: true}, ['writing'])).toBe('Payments lead, writing');
    expect(personMeta(null, [])).toBeNull();
    const waiting = claim({id: 'w', state: 'waiting'});
    const intent = claim({id: 'i', mode: 'intent'});
    const held = claim({id: 'h'});
    expect(claimOrder([waiting, intent, held]).map((one) => one.id)).toEqual(['h', 'i', 'w']);
  });

  it('counts the holders of a shared claim', () => {
    const shared = (id: string) => claim({id, mode: 'shared', resource_key: 'path:docs/architecture.md'});
    const counts = sharedHolders([{session: anaSession, step: null, claims: [shared('a'), shared('b')]}, {session: benSession, step: null, claims: [shared('c')]}]);
    expect(counts.get('path:docs/architecture.md')).toBe(3);
  });

  it('summarizes what changed for the live region', () => {
    const after = rows
      .filter((row) => row.session.id !== 'ses_ana2')
      .map((row) => (row.session.id === 'ses_ben' ? {...row, session: {...row.session, state: 'stale' as const}, claims: []} : row));
    const change = boardChange(rows, after);
    expect(change).toEqual({claims: 1, stale: 1, ended: ['Ana Ruiz’s session ended.']});
    expect(changeSummary(change)).toBe('Live updated: 1 claim changed, 1 session went stale, 1 session ended.');
    expect(changeSummary(boardChange(rows, rows))).toBeNull();
  });

  it('says a chat that leaves the board ended as a Claude chat, whatever its agent’s label (D1039)', () => {
    // Ben's chat agent, labelled Claude Cowork, through the Claude connector: the server names its surface claude.ai.
    const benChat = session({id: 'ses_ben_chat', member: ben, agent: agentOf('agt_ben_cowork', 'mcp:claude-ai', 'Claude Cowork'), host_kind: 'mcp:claude-ai', host_detected: 'declared', surface: 'claude.ai', device: {id: 'dev_ben_claude', name: 'Claude', kind: 'connector'}});
    const before = [{session: benChat, step: null, claims: []}, {session: anaSession, step: null, claims: []}];
    expect(boardChange(before, []).ended).toEqual(['Ben Okafor’s Claude chat ended.', 'Ana Ruiz’s session ended.']);
    expect(endedLine(benChat)).toBe('Ben Okafor’s Claude chat ended.');
  });

  it('lists every project in All projects with who works now and its first wait, waits first, then by name', () => {
    const project = (key: string, name: string) => ({id: `prj_${key.split('/')[1]}`, key, name}) as Project;
    const projects = [project('acme/ledger', 'Ledger'), project('acme/payments', 'Payments'), project('acme/eu-fee-launch', 'EU fee launch')];
    const heldByAna = claim({id: 'clm_users', holder: holder(ana), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}, resource_key: 'path:src/api/users.py', queue_length: 1});
    const benWaitsForAna = claim({id: 'clm_w', state: 'waiting', queue_position: 1, holder: holder(ben), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}, resource_key: 'path:src/api/users.py', lease_end: null});
    const across = acrossRows(
      projects,
      liveRows({
        generated_at: '2026-12-21T09:42:05Z',
        sessions: [
          {session: benSession, step: null, claims: [benWaitsForAna]},
          {session: anaSession, step: null, claims: [heldByAna]},
          // A second conversation of the same agent adds a row, not an agent.
          {session: {...anaSession, id: 'ses_a2'}, step: null, claims: []},
          {session: {...leaSession, state: 'active', project: {id: 'prj_eu-fee-launch', key: 'acme/eu-fee-launch'}}, step: null, claims: []},
        ],
      }),
      'mem_ana',
    );
    expect(across.map((row) => [row.project.name, row.working, row.wait])).toEqual([
      ['Payments', '2 people and 2 agents', 'Ben waits for src/api/users.py, which you hold'],
      ['EU fee launch', '1 person and 1 agent', null],
      ['Ledger', null, null],
    ]);
    expect(acrossContext(across, null)).toBe('2 of 3 projects have people working now; Ben waits for src/api/users.py');
  });

  it('names a wait for a whole watched folder by the folder, in All projects and on the reader’s line', () => {
    const payments = {id: 'prj_payments', key: 'acme/payments', name: 'Payments'} as Project;
    const folder = {id: 'src_share', kind: 'folder', name: 'Pricing share'} as const;
    const whole = {kind: 'path' as const, patterns: [], branches: '**', source: 'src_share'};
    const anaDrafts = claim({id: 'clm_drafts', holder: holder(ana), resource: whole, source: folder, resource_key: 'k:drafts', queue_length: 1});
    const benAsks = claim({id: 'clm_drafts_ben', state: 'waiting', queue_position: 1, holder: holder(ben), resource: whole, source: folder, resource_key: 'k:drafts', lease_end: null});
    const rows = liveRows({generated_at: '2026-12-21T09:42:05Z', sessions: [{session: benSession, step: null, claims: [benAsks]}, {session: anaSession, step: null, claims: [anaDrafts]}]});
    expect(acrossRows([payments], rows, 'mem_ana')[0].wait).toBe('Ben waits for the whole folder, which you hold');
    expect(readerWait([benAsks, anaDrafts], 'mem_ana')).toBe('Ben waits for the whole folder');
    // Only a wait on a claim the reader holds is theirs.
    expect(readerWait([benAsks, anaDrafts], 'mem_lea')).toBeNull();
  });

  it('counts a person once across projects when a service account acts for them in two sessions', () => {
    const payments = {id: 'prj_payments', key: 'acme/payments', name: 'Payments'} as Project;
    const forLea = (id: string) => session({id, member: null, service_account: 'sva_forge', on_behalf_of: lea, agent: agentOf(`agt_${id}`, 'codex', 'Codex'), device: {id: 'dev_ci', name: 'ci-runner', kind: 'local'}});
    const across = acrossRows([payments], liveRows({generated_at: '2026-12-21T09:42:05Z', sessions: [{session: forLea('ses_f1'), run_step: null, claims: []}, {session: forLea('ses_f2'), run_step: null, claims: []}]}), 'mem_ana');
    expect(across[0].working).toBe('1 person and 2 agents');
  });
  describe('sub-agents under a session (R1.4, AC-469)', () => {
    const clock = (at: Date) => at.toISOString().slice(11, 16);
    const writeTests = {run: {id: 'run_refunds', goal: {text: 'Refunds split', author: ana}}, id: 'stp_3', number: 3, name: 'Write tests', of: 5, more: 0};
    const lane = (id: string, label: string, extra: Partial<Lane> = {}): Lane => ({id, label, started_at: '2026-12-21T10:31:00Z', ...extra});

    it('lists a live sub-agent on a line under its one session: the row’s step as Step 3 of 5, Same place, since its start', () => {
      const withLane = session({id: 'ses_ana', member: ana, agent: anaCode, device: anaMbp, lanes: [lane('lan_1', 'test writer', {step: 'stp_3'}), lane('lan_0', 'old helper', {ended_at: '2026-12-21T10:20:00Z', outcome: 'done'})]});
      const {lines, more} = subAgentLines({session: withLane, runStep: writeTests, step: null, claims: []}, new Map(), clock);
      expect(lines.map(({id, label, place, doing, since}) => ({id, label, place, doing, since}))).toEqual([{id: 'lan_1', label: 'test writer', place: null, doing: 'Step 3 of 5', since: 'since 10:31'}]);
      expect(lines[0].of).toBe('a sub-agent of Ana Ruiz’s Claude Code on ana-mbp');
      expect(more).toBe(0);
    });

    it('names another step by its name and number, puts step lines first by number, the rest newest first, three at most', () => {
      const lanes = [
        lane('lan_a', 'rounding checker', {started_at: '2026-12-21T10:40:00Z'}),
        lane('lan_b', 'docs writer', {step: 'stp_4'}),
        lane('lan_c', 'export pager', {step: 'stp_3'}),
        lane('lan_d', 'fact finder', {started_at: '2026-12-21T10:38:00Z'}),
        lane('lan_e', 'old one', {started_at: '2026-12-21T10:01:00Z'}),
      ];
      const steps = new Map([['stp_4', {number: 4, name: 'Write the docs', of: 5}]]);
      const {lines, more} = subAgentLines({session: session({id: 'ses_lea', lanes}), runStep: writeTests, step: null, claims: []}, steps, clock);
      expect(lines.map((line) => [line.label, line.doing])).toEqual([
        ['export pager', 'Step 3 of 5'],
        ['docs writer', 'Write the docs, step 4 of 5'],
        ['rounding checker', 'No step named'],
      ]);
      expect(more).toBe(2);
    });

    it('tells the live region when a sub-agent of a session still on the board finishes', () => {
      const before = [{session: session({id: 'ses_ana', lanes: [lane('lan_1', 'test writer'), lane('lan_2', 'scout')]}), step: null, claims: []}];
      const after = [{session: session({id: 'ses_ana', lanes: [lane('lan_1', 'test writer', {ended_at: '2026-12-21T10:40:00Z', outcome: 'done'}), lane('lan_2', 'scout')]}), step: null, claims: []}];
      expect(changeSummary(boardChange(before, after))).toBe('Live updated: 1 sub-agent finished.');
      expect(changeSummary(boardChange(before, before))).toBeNull();
    });

    it('says what a sub-agent with no step does from its own activity, else No step named, and where from its scope', () => {
      const activity = {id: 'act_1', session: 's', item: 'T-1', lane: 'lan_f', title: 'Check DE caps', state: 'running' as const, started_at: '2026-12-21T10:32:00Z'};
      const lanes = [lane('lan_f', 'fact finder', {scope_patterns: ['docs/ledger/**', 'docs/api/**', 'docs/faq.md']}), lane('lan_g', 'scout', {started_at: '2026-12-21T10:30:00Z'})];
      const {lines} = subAgentLines({session: session({id: 's', branch: 'feat/refunds', current_activity: activity, lanes}), runStep: null, step: null, claims: []}, new Map(), clock);
      expect(lines.map(({label, place, doing}) => ({label, place, doing}))).toEqual([
        {label: 'fact finder', place: {text: 'docs/ledger/**', key: true, more: 2}, doing: 'Check DE caps'},
        {label: 'scout', place: null, doing: 'No step named'},
      ]);
    });
  });
});
