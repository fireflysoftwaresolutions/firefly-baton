import type {Agent, Member, MemberMergePreview, Team} from 'baton-ui';
import {ana, ben, claim, lea, session} from 'baton-ui/testing';
import {devicesAndAgents, memberAgents, membersContext, mergeLines, mergeToast, placeholderLine, removeLines, roleWord, teamsOf, workingWords} from './members-model';

const member = (id: string, name: string, extra: Partial<Member> = {}): Member => ({id, kind: 'person', status: 'active', org_role: 'member', display_name: name, version: 1, ...extra});
const teams: Team[] = [
  {id: 't1', name: 'Payments', archived: false, version: 1, members: [{member: lea, role: 'lead'}, {member: ana, role: 'member'}]},
  {id: 't2', name: 'Ledger', archived: false, version: 1, members: [{member: ana, role: 'member'}]},
];

describe('members model', () => {
  it('counts the people of the organization only: a placeholder from an import is its own row, not the page’s first line', () => {
    const all = [member('mem_ana', 'Ana Ruiz'), member('mem_lea', 'Lea Park'), member('p', 'ana@old-mac', {kind: 'placeholder'}), member('x', 'Former member 7', {status: 'erased'})];
    expect(membersContext('Acme', all)).toBe('2 people in Acme');
    expect(membersContext('Acme', [member('mem_ana', 'Ana Ruiz')])).toBe('1 person in Acme');
  });

  it('names each person’s teams with their role, and says when there is none', () => {
    expect(teamsOf(member('mem_ana', 'Ana Ruiz'), teams)).toBe('Payments; Ledger');
    expect(teamsOf(member('mem_lea', 'Lea Park'), teams)).toBe('Payments, lead');
    expect(teamsOf(member('mem_ida', 'Ida Novak'), teams)).toBe('No team');
    expect(roleWord(member('p', 'ana@old-mac', {kind: 'placeholder'}))).toBe('Placeholder');
    expect(roleWord(member('x', 'Former member 7', {status: 'erased'}))).toBe('None');
    expect(roleWord(member('o', 'Omar Haddad', {org_role: 'admin'}))).toBe('Admin');
    expect(placeholderLine(member('p', 'ana@old-mac', {kind: 'placeholder', created_at: '2026-12-21T08:00:00Z'}), 'Europe/Madrid')).toBe('From the devkit import, Dec 21');
  });

  it('counts the machines and the agents that act for a person, a cloud agent by its name', () => {
    expect(devicesAndAgents(2, {agents: 2, cloud: 0})).toBe('2 devices, 2 agents');
    expect(devicesAndAgents(1, {agents: 1, cloud: 0})).toBe('1 device, 1 agent');
    expect(devicesAndAgents(1, {agents: 0, cloud: 0})).toBe('1 device, no agent');
    expect(devicesAndAgents(0, {agents: 1, cloud: 1})).toBe('1 cloud agent');
    expect(devicesAndAgents(0, {agents: 2, cloud: 1})).toBe('2 agents');
    expect(devicesAndAgents(0, {agents: 0, cloud: 0})).toBe('No device, no agent');
    expect(devicesAndAgents(null, {agents: 1, cloud: 0})).toBe('1 agent');
    expect(devicesAndAgents(null, {agents: 0, cloud: 0})).toBe('No agent');
  });

  it('counts a person’s agents, never their devices or sessions, names them as My agents does, and counts those working now (R46.9, AC-435)', () => {
    const agent = (id: string, member: typeof lea, host_kind: string, label: string, device: Agent['device']): Agent => ({id, member, host_kind, label, device, version: 1});
    const mbp = {id: 'dev_lea_mbp', name: 'lea-mbp', kind: 'local' as const};
    const chats = {id: 'dev_claude_lea', name: 'Claude', kind: 'connector' as const};
    const code = agent('agt_code', lea, 'claude-code', 'Claude Code', mbp);
    const cowork = agent('agt_cowork', lea, 'mcp:claude-ai', 'Claude Cowork', chats);
    const codex = agent('agt_codex', ben, 'codex', 'Codex', {id: 'dev_ben_xps', name: 'ben-xps', kind: 'local'});
    const ran = (id: string, of: Agent, state: 'active' | 'idle' | 'ended') => session({id, member: lea, agent: {id: of.id, host_kind: of.host_kind, label: of.label}, device: of.device!, state});
    // Claude Cowork has two live sessions, in claude.ai and in Cowork: one agent working now.
    const sessions = [ran('s1', cowork, 'active'), ran('s2', cowork, 'idle'), ran('s3', code, 'ended')];
    expect(memberAgents('mem_lea', [code, cowork, codex], sessions)).toEqual({count: {agents: 2, cloud: 0}, names: ['Claude Code on lea-mbp', 'Claude Cowork'], working: 1});
    expect(memberAgents('mem_tom', [code, cowork, codex], sessions)).toEqual({count: {agents: 0, cloud: 0}, names: [], working: 0});
    // Without the agent list, the agents that ran the person's sessions.
    expect(memberAgents('mem_lea', null, sessions)).toEqual({count: {agents: 2, cloud: 0}, names: ['Claude Code on lea-mbp', 'Claude Cowork'], working: 1});
    // The person herself in the console or a terminal (host_kind direct) is never one of her agents (D726).
    const direct = agent('agt_direct', lea, 'direct', '', mbp);
    const inTerminal = session({id: 's4', member: lea, agent: {id: direct.id, host_kind: 'direct', label: ''}, host_kind: 'direct', device: mbp, state: 'active'});
    expect(memberAgents('mem_lea', [code, cowork, direct], [...sessions, inTerminal])).toEqual({count: {agents: 2, cloud: 0}, names: ['Claude Code on lea-mbp', 'Claude Cowork'], working: 1});
    expect(memberAgents('mem_lea', null, [...sessions, inTerminal])).toEqual({count: {agents: 2, cloud: 0}, names: ['Claude Code on lea-mbp', 'Claude Cowork'], working: 1});
    // An idle session is live: its agent works now (R46.9).
    expect(memberAgents('mem_lea', [code], [ran('s4', code, 'idle')]).working).toBe(1);
    expect(workingWords(2)).toBe('2 agents');
    expect(workingWords(1)).toBe('1 agent');
    expect(workingWords(0)).toBe('none');
  });

  it('gives git path claims to the successor’s latest coding session, never a chat', () => {
    const sessions = [
      session({id: 'chat', member: lea, agent: {id: 'agt_c', host_kind: 'mcp:claude-ai', label: 'Claude'}, host_kind: 'mcp:claude-ai', device: {id: 'dev_c', name: 'claude.ai', kind: 'connector'}, state: 'active', started_at: '2026-12-21T09:30:00Z'}),
      session({id: 'old', member: lea, state: 'idle', started_at: '2026-12-21T08:00:00Z'}),
      session({id: 'new', member: lea, state: 'active', started_at: '2026-12-21T09:00:00Z', device: {id: 'dev_l', name: 'lea-mbp', kind: 'local'}}),
    ];
    const facts = {member: member('mem_ana', 'Ana Ruiz'), successor: member('mem_lea', 'Lea Park'), liveSessions: 2, devices: 2, tokens: 3, claims: [claim({}), claim({id: 'b'})], openItems: 3, successorSessions: sessions, parkedUntil: '18:42', project: 'Payments'};
    expect(removeLines(facts)).toEqual([
      '2 live sessions end now, and Ana’s 2 devices and 3 tokens stop working within 5 seconds.',
      'Ana’s 2 claims move to Lea Park’s Claude Code session on lea-mbp with new tokens.',
      '3 open items assigned to Ana are assigned to Lea Park.',
      'Ana’s waiting requests and team assignments are removed.',
      'Ana’s records stay, under the same name. Erasing the personal data is a separate data request.',
    ]);
    expect(removeLines({...facts, successorSessions: [sessions[0]]})[1]).toBe('Ana’s 2 claims are parked for Lea Park’s next coding session in Payments, until 18:42.');
    expect(removeLines({...facts, lockedItems: ['Refunds API'], handoffToSuccessor: true})[1]).toBe(
      'Ana’s 2 claims move to Lea Park’s Claude Code session on lea-mbp with new tokens, and so does the lock on Refunds API. Ana’s pending handoff to Lea Park is accepted with them.',
    );
    expect(removeLines({...facts, claims: [], lockedItems: ['Refunds API']})[1]).toBe('The lock on Refunds API moves to Lea Park.');
  });

  it('sends claims that are not git paths to the successor’s chat when no coding session is live (D93)', () => {
    const chat = session({id: 'chat', member: lea, agent: {id: 'agt_c', host_kind: 'mcp:claude-ai', label: 'Claude'}, host_kind: 'mcp:claude-ai', host_detected: 'declared', surface: 'claude.ai', device: {id: 'dev_c', name: 'Claude', kind: 'connector'}});
    const section = claim({id: 'doc', resource: {kind: 'doc_part', document: 'rollout.docx', part: {scheme: 'heading', path: ['Rollout', 'Plan'], label: 'Rollout/Plan'}, branches: '**'}});
    const code = claim({id: 'code', resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});
    const facts = {member: member('mem_ana', 'Ana Ruiz'), successor: member('mem_lea', 'Lea Park'), liveSessions: 1, devices: 1, tokens: 1, claims: [code, section], openItems: 0, successorSessions: [chat], parkedUntil: '18:42', project: 'Payments'};
    expect(removeLines(facts).slice(1, 3)).toEqual([
      'Ana’s claim on Rollout/Plan in rollout.docx moves to Lea Park’s Claude chat with a new token.',
      'Ana’s claim on src/api/users.py is parked for Lea Park’s next coding session in Payments, until 18:42.',
    ]);
    expect(removeLines({...facts, successorSessions: []})[1]).toBe(
      'src/api/users.py is parked for Lea Park’s next coding session in Payments, and Rollout/Plan in rollout.docx for the next session there, a chat included, until 18:42.',
    );
    expect(removeLines({...facts, claims: [section], successorSessions: []})[1]).toBe('Ana’s claim on Rollout/Plan in rollout.docx is parked for Lea Park’s next session in Payments, a chat included, until 18:42.');
  });

  it('names the sections of one document once, under it, in where a removed member’s claims go', () => {
    const chat = session({id: 'chat', member: lea, agent: {id: 'agt_c', host_kind: 'mcp:claude-ai', label: 'Claude'}, host_kind: 'mcp:claude-ai', host_detected: 'declared', surface: 'claude.ai', device: {id: 'dev_c', name: 'Claude', kind: 'connector'}});
    const section = (title: string) => claim({id: title, resource: {kind: 'doc_part', document: 'rollout.docx', part: {scheme: 'heading', path: [title]}, branches: '**'}});
    const code = claim({id: 'code', resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});
    const facts = {member: member('mem_ana', 'Ana Ruiz'), successor: member('mem_lea', 'Lea Park'), liveSessions: 1, devices: 1, tokens: 1, claims: [code, section('Plan'), section('Risks')], openItems: 0, successorSessions: [chat], parkedUntil: '18:42', project: 'Payments'};
    expect(removeLines(facts)[1]).toBe('Ana’s claims on Plan and Risks in rollout.docx move to Lea Park’s Claude chat with new tokens.');
    expect(removeLines({...facts, successorSessions: []})[1]).toBe(
      'src/api/users.py is parked for Lea Park’s next coding session in Payments, and Plan and Risks in rollout.docx for the next session there, a chat included, until 18:42.',
    );
  });

  // AC-189 (R16.12): the merge dialog's counts, before it runs, and "This cannot be undone."
  it('counts what a merge attributes, from the preview', () => {
    const preview: MemberMergePreview = {placeholder: {id: 'p', display_name: 'ana@old-mac'}, into: ana, counts: {imported_records: 1204, items: 312, plans: 0, lessons: 2400, lessons_unconfirmed: 2400, comments: 0, session_lines: 9}};
    expect(mergeLines(preview)).toEqual([
      '1,204 imported records, 312 items and 2,400 lessons are attributed to Ana Ruiz from now on.',
      '2,400 lessons still wait for confirmation in Lessons to confirm; merging confirms none of them.',
      'ana@old-mac leaves this list. The journal keeps the import as it was and adds the merge, with you and your reason.',
      'This cannot be undone.',
    ]);
    expect(mergeToast(preview)).toBe('Merged. Ana Ruiz is now named on 1,204 imported records, 312 items and 2,400 lessons.');
  });

  // AC-198: the merge dialog counts the placeholder's lessons that still wait for confirmation, not every lesson it moves.
  it('says how many of the placeholder’s lessons still wait for confirmation, leaving out those confirmed before', () => {
    const preview = (lessons: number, waiting: number): MemberMergePreview => ({placeholder: {id: 'p', display_name: 'Unmapped person 1'}, into: ana, counts: {imported_records: 0, items: 0, plans: 0, lessons, lessons_unconfirmed: waiting, comments: 0, session_lines: 0}});
    expect(mergeLines(preview(6, 5))).toEqual([
      '6 lessons are attributed to Ana Ruiz from now on.',
      '5 lessons still wait for confirmation in Lessons to confirm; merging confirms none of them.',
      'Unmapped person 1 leaves this list. The journal keeps the import as it was and adds the merge, with you and your reason.',
      'This cannot be undone.',
    ]);
    expect(mergeLines(preview(6, 1))[1]).toBe('1 lesson still waits for confirmation in Lessons to confirm; merging confirms none of them.');
    expect(mergeLines(preview(6, 0))[1]).toBe('Unmapped person 1 leaves this list. The journal keeps the import as it was and adds the merge, with you and your reason.');
  });
});
