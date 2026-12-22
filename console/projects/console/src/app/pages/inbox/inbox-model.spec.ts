import type {Claim, InboxItem} from 'baton-ui';
import {ben, claim, holder, lea, session} from 'baton-ui/testing';
import {acceptOutcome, acceptToast, claimTargets, declineLines, inboxAnswer, isCodingSession, sortRows, waitersBehind, type ClaimTarget, type InboxRowView} from './inbox-model';

const zone = 'Europe/Madrid';
const now = new Date('2026-12-21T09:42:05Z');
const item = (id: string, kind: InboxItem['kind'], created = '2026-12-21T09:00:00Z'): InboxItem => ({id, kind, ref: id, summary: id, created_at: created, actions: []});
const row = (id: string, kind: InboxItem['kind'], due: string | null, who: string, noun: string, waiting = true, created?: string): InboxRowView => ({
  item: item(id, kind, created),
  waiting,
  facts: {who, due, dueWord: noun === 'handoff' ? 'expires' : 'due', label: kind, noun},
});

const coding = session({id: 'ses_lea_cc', member: lea, device: {id: 'dev_lea', name: 'lea-mbp', kind: 'local'}, last_seen_at: '2026-12-21T09:42:00Z'});
const chat = session({id: 'ses_lea_chat', member: lea, host_kind: 'claude', agent: {id: 'a', host_kind: 'claude', label: 'Claude'}, device: {name: 'Claude', kind: 'connector'}, last_seen_at: '2026-12-21T09:40:00Z'});
const waiter: Claim = claim({id: 'clm_w', state: 'waiting', queue_position: 1, holder: holder(ben), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});
const carried = [claim({id: 'a'}), claim({id: 'b', mode: 'intent', resource: {kind: 'path', patterns: ['docs/refunds.md'], branches: '**'}})];
const facts = {claims: carried, firstWaiters: [waiter], items: ['Refunds API'], runs: 1, project: 'Payments', parkedUntil: '18:42', maxHoldHours: 8, connectorLeaseMinutes: 60};
const section = claim({
  id: 'clm_section',
  enforcement: 'advisory',
  resource: {kind: 'doc_part', document: 'rollout.docx', part: {scheme: 'heading', path: ['Rollout', 'Plan']}, branches: '**'},
});
const users = claim({id: 'clm_users', resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});
const question = claim({id: 'clm_question', enforcement: 'advisory', resource: {kind: 'named', named: 'question:eu-fees-de', branches: '**'}});
const europe = claim({
  id: 'clm_europe',
  enforcement: 'advisory',
  resource: {kind: 'doc_part', document: 'EU fee study.docx', part: {scheme: 'heading', path: ['Market sizing', 'Europe']}, branches: '**'},
});
const claudeAi = session({
  id: 'ses_lea_web',
  member: lea,
  host_kind: 'claude',
  host_detected: 'claude.ai',
  agent: {id: 'a2', host_kind: 'claude', label: 'Claude'},
  device: {name: 'Claude', kind: 'connector'},
  last_seen_at: '2026-12-21T09:42:00Z',
});
const cowork = session({
  id: 'ses_ben_cowork',
  member: ben,
  host_kind: 'claude',
  agent: {id: 'a3', host_kind: 'claude', label: 'Claude Cowork'},
  device: {name: 'Claude', kind: 'connector'},
  last_seen_at: '2026-12-21T09:42:00Z',
});
const signIn = session({id: 'ses_lea_console', member: lea, host_kind: 'console', device: {name: 'Firefox', kind: 'web_console'}, last_seen_at: '2026-12-21T09:42:04Z'});
const ids = (choices: readonly ClaimTarget[]) => choices.map((one) => (one.kind === 'session' ? one.session.id : one.kind));

describe('inbox model', () => {
  it('keeps the inbox’s own order, newest first, for what waits and for what is for information', () => {
    // listInbox answers newest first (D217): the console sorts neither list by kind or due time.
    const sorted = sortRows([
      row('decision', 'decision', null, 'Ben Okafor', 'decision', true, '2026-12-21T09:30:00Z'),
      row('new', 'break', null, 'Omar Haddad', 'break', false, '2026-12-21T08:00:00Z'),
      row('handoff', 'handoff', '2026-12-22T01:00:00Z', 'Ana Ruiz', 'handoff', true, '2026-12-21T09:10:00Z'),
      row('request', 'request', '2026-12-21T11:00:00Z', 'Cara Lind', 'request', true, '2026-12-21T09:05:00Z'),
      row('old', 'mention', null, 'Ben Okafor', 'mention', false, '2026-12-20T09:00:00Z'),
    ]);
    expect(sorted.waiting.map((one) => one.item.id)).toEqual(['decision', 'handoff', 'request']);
    expect(sorted.information.map((one) => one.item.id)).toEqual(['new', 'old']);
  });

  it('answers with the count and what ends first, wherever it sits in the list', () => {
    const waiting = sortRows([row('handoff', 'handoff', '2026-12-22T01:00:00Z', 'Ana Ruiz', 'handoff'), row('request', 'request', '2026-12-21T11:00:00Z', 'Cara Lind', 'request')]).waiting;
    expect(inboxAnswer(waiting, now, zone)).toBe('2 things wait for you; Cara Lind’s request ends first, at 12:00');
    expect(inboxAnswer([waiting[0]], now, zone)).toBe('1 thing waits for you; the handoff from Ana Ruiz ends first, at Dec 22, 02:00');
    expect(inboxAnswer([row('decision', 'decision', null, 'Ben Okafor', 'decision')], now, zone)).toBe('1 thing waits for you');
    expect(inboxAnswer([], now, zone)).toBe('Nothing waits for you');
  });

  it('offers coding sessions first with the latest preselected, never a chat', () => {
    const {choices, preselected} = claimTargets([chat, coding, signIn], 'ses_ana_cc', carried);
    expect(ids(choices)).toEqual(['ses_lea_cc', 'ses_lea_chat']);
    expect(preselected?.kind === 'session' && preselected.session.id).toBe('ses_lea_cc');
    expect(isCodingSession(chat)).toBe(false);
  });

  it('puts the next coding session first when no coding session is live', () => {
    const {choices, preselected} = claimTargets([chat], null, carried);
    expect(ids(choices)).toEqual(['next', 'ses_lea_chat']);
    expect(preselected?.kind).toBe('next');
    expect(ids(claimTargets([], null, carried).choices)).toEqual(['next']);
  });

  it('says where the claims go and who keeps waiting, for each choice', () => {
    expect(acceptOutcome({kind: 'session', session: coding}, facts)).toBe(
      'When you accept, Claude Code on lea-mbp holds src/api/** and docs/refunds.md with new tokens, you become the assignee of Refunds API, and you own its run. Ben Okafor keeps waiting for src/api/users.py, now behind you.',
    );
    expect(acceptOutcome({kind: 'session', session: chat}, facts, {code: '10:50', other: null})).toBe(
      'When you accept, your Claude chat holds src/api/** and docs/refunds.md while you use it. They end 10 minutes after the chat’s last call to baton, at 10:50 unless you use it again, and then Ben Okafor gets src/api/users.py. You become the assignee of Refunds API, and you own its run.',
    );
    expect(acceptOutcome({kind: 'next'}, facts)).toBe(
      'baton parks src/api/** and docs/refunds.md for you: others see them as parked for you and wait behind them. Your next coding session in Payments adopts them with new tokens. If none starts by 18:42 (Payments’ maximum hold of 8 hours), they expire and Ben Okafor gets src/api/users.py. Your inbox warns you 10 minutes before. When you accept, you become the assignee of Refunds API, and you own its run.',
    );
  });

  it('splits a mixed handoff when only a chat is live: code parks, the section goes to the chat', () => {
    const mixed = [users, section];
    const {choices, preselected} = claimTargets([claudeAi], null, mixed);
    expect(ids(choices)).toEqual(['split', 'ses_lea_web']);
    expect(preselected?.kind).toBe('split');
    const plain = {...facts, claims: mixed, firstWaiters: [], items: [], runs: 0};
    expect(acceptOutcome(preselected, plain)).toBe(
      'When you accept, your claude.ai chat holds Rollout/Plan in rollout.docx with a new token, and baton parks src/api/users.py for your next coding session in Payments until 18:42. Others see it as parked for you.',
    );
    expect(acceptToast(preselected, mixed, 'Payments', '18:42')).toBe(
      'Accepted. Your claude.ai chat holds Rollout/Plan in rollout.docx; src/api/users.py is parked for your next coding session in Payments, until 18:42.',
    );
    expect(acceptOutcome({kind: 'session', session: claudeAi}, plain, {code: '10:52', other: '10:42'})).toBe(
      'When you accept, your claude.ai chat holds src/api/users.py and Rollout/Plan in rollout.docx with new tokens. Its claim on src/api/users.py ends 10 minutes after its last call to baton, at 10:52 unless you use it again; Rollout/Plan in rollout.docx lasts 60 minutes after that call and renews while you use it.',
    );
    expect(acceptOutcome({kind: 'next'}, plain)).toContain(
      'Your next coding session in Payments adopts src/api/users.py, and your next session there, a chat or Cowork session included, adopts Rollout/Plan in rollout.docx, with new tokens.',
    );
  });

  it('gives documents and questions to the latest Cowork session, and to a coding session when one is live', () => {
    const docs = [europe, question];
    const study = {...facts, claims: docs, firstWaiters: [], items: [], runs: 0, project: 'Fee pricing study'};
    const alone = claimTargets([cowork], null, docs);
    expect(ids(alone.choices)).toEqual(['ses_ben_cowork']);
    expect(alone.preselected?.kind === 'session' && alone.preselected.session.id).toBe('ses_ben_cowork');
    expect(acceptOutcome(alone.preselected, study, {code: null, other: '11:42'})).toBe(
      'When you accept, your Cowork session holds Market sizing/Europe in EU fee study.docx and question:eu-fees-de with new tokens. They last 60 minutes after its last call to baton and renew while you use it: at 11:42 unless you use it again. Nobody waits for them.',
    );
    expect(acceptToast(alone.preselected, docs, 'Fee pricing study', null)).toBe('Accepted. Your Cowork session holds Market sizing/Europe in EU fee study.docx and question:eu-fees-de now.');
    const withCoding = claimTargets([cowork, coding], null, docs);
    expect(withCoding.preselected?.kind === 'session' && withCoding.preselected.session.id).toBe('ses_lea_cc');
    const none = claimTargets([signIn], null, docs);
    expect(ids(none.choices)).toEqual(['next']);
    expect(acceptToast(none.preselected, docs, 'Fee pricing study', '18:42')).toBe(
      'Accepted. Market sizing/Europe in EU fee study.docx and question:eu-fees-de are parked for your next session in Fee pricing study, until 18:42.',
    );
  });

  it('names where the claims went in the toast', () => {
    expect(acceptToast({kind: 'session', session: coding}, carried, 'Payments', null)).toBe('Accepted. Claude Code on lea-mbp holds src/api/** and docs/refunds.md now.');
    expect(acceptToast({kind: 'next'}, carried, 'Payments', '18:42')).toBe('Accepted. src/api/** and docs/refunds.md are parked for your next coding session in Payments, until 18:42.');
    expect(acceptToast({kind: 'session', session: chat}, carried, 'Payments', null)).toBe('Accepted. Your Claude chat holds src/api/** and docs/refunds.md now.');
  });

  it('says what declining does, by whether the sender’s session is live', () => {
    expect(declineLines('Ana Ruiz', true, carried, [waiter], ['Refunds API'], 1)).toEqual([
      'Ana’s session is live, so src/api/** and docs/refunds.md go back to it with new tokens.',
      'Ben Okafor keeps waiting for src/api/users.py, behind Ana.',
      'Refunds API and its run stay with Ana.',
    ]);
    expect(declineLines('Ana Ruiz', false, carried, [waiter], [], 0)).toEqual([
      'Ana’s session is not live, so src/api/** and docs/refunds.md are released, and Ben Okafor, 1st waiting, gets src/api/users.py.',
    ]);
  });

  it('names each waiter by what they asked for', () => {
    expect(waitersBehind([waiter])).toBe('Ben Okafor keeps waiting for src/api/users.py, now behind you.');
    expect(waitersBehind([])).toBeNull();
  });
});
