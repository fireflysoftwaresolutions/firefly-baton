import type {Claim} from '../api';
import {ben, claim, holder, lea, session} from '../../../testing';
import {defaultDestinations, isCodingSession} from './claim-destinations';
import {acceptOutcome, acceptToast, claimTargets, declineLines, waitersBehind, type ClaimTarget} from './claim-targets';

const coding = session({id: 'ses_lea_cc', member: lea, device: {id: 'dev_lea', name: 'lea-mbp', kind: 'local'}, last_seen_at: '2026-12-21T09:42:00Z'});
const chat = session({id: 'ses_lea_chat', member: lea, host_kind: 'mcp:claude-ai', agent: {id: 'a', host_kind: 'mcp:claude-ai', label: 'Claude'}, device: {name: 'Claude', kind: 'connector'}, last_seen_at: '2026-12-21T09:40:00Z'});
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
  host_kind: 'mcp:claude-ai',
  host_detected: 'declared',
  surface: 'claude.ai',
  agent: {id: 'a2', host_kind: 'mcp:claude-ai', label: 'Claude'},
  device: {name: 'Claude', kind: 'connector'},
  last_seen_at: '2026-12-21T09:42:00Z',
});
// Ben's chat agent, which he labelled Claude Cowork: a Claude chat like any other through the connector (D1039).
const cowork = session({
  id: 'ses_ben_cowork',
  member: ben,
  host_kind: 'mcp:claude-ai',
  host_detected: 'declared',
  surface: 'claude.ai',
  agent: {id: 'a3', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'},
  device: {name: 'Claude', kind: 'connector'},
  last_seen_at: '2026-12-21T09:42:00Z',
});
const signIn = session({id: 'ses_lea_console', member: lea, host_kind: 'direct', device: {name: 'Firefox', kind: 'web_console'}, last_seen_at: '2026-12-21T09:42:04Z'});
const ids = (choices: readonly ClaimTarget[]) => choices.map((one) => (one.kind === 'session' ? one.session.id : one.kind));

describe('where accepted claims go', () => {
  // AC-147: the console inbox preselects the receiver's latest coding session, the one an acceptance keeps.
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
      'When you accept, your Claude chat holds Rollout/Plan in rollout.docx with a new token, and baton parks src/api/users.py for your next coding session in Payments until 18:42. Others see it as parked for you.',
    );
    expect(acceptToast(preselected, mixed, 'Payments', '18:42')).toBe(
      'Accepted. Your Claude chat holds Rollout/Plan in rollout.docx; src/api/users.py is parked for your next coding session in Payments, until 18:42.',
    );
    expect(acceptOutcome({kind: 'session', session: claudeAi}, plain, {code: '10:52', other: '10:42'})).toBe(
      'When you accept, your Claude chat holds src/api/users.py and Rollout/Plan in rollout.docx with new tokens. Its claim on src/api/users.py ends 10 minutes after its last call to baton, at 10:52 unless you use it again; Rollout/Plan in rollout.docx lasts 60 minutes after that call and renews while you use it.',
    );
    expect(acceptOutcome({kind: 'next'}, plain)).toContain(
      'Your next coding session in Payments adopts src/api/users.py, and your next session there, a chat included, adopts Rollout/Plan in rollout.docx, with new tokens.',
    );
  });

  it('gives documents and questions to the latest chat, and to a coding session when one is live', () => {
    const docs = [europe, question];
    const study = {...facts, claims: docs, firstWaiters: [], items: [], runs: 0, project: 'Fee pricing study'};
    const alone = claimTargets([cowork], null, docs);
    expect(ids(alone.choices)).toEqual(['ses_ben_cowork']);
    expect(alone.preselected?.kind === 'session' && alone.preselected.session.id).toBe('ses_ben_cowork');
    expect(acceptOutcome(alone.preselected, study, {code: null, other: '11:42'})).toBe(
      'When you accept, your Claude chat holds Market sizing/Europe in EU fee study.docx and Question: eu-fees-de until 11:42, and longer while it keeps working on them. No one waits for them.',
    );
    // With no end time known, the connector lease says how long: never tokens or calls to baton.
    expect(acceptOutcome(alone.preselected, study)).toBe(
      'When you accept, your Claude chat holds Market sizing/Europe in EU fee study.docx and Question: eu-fees-de for 60 minutes, and longer while it keeps working on them. No one waits for them.',
    );
    expect(acceptToast(alone.preselected, docs, 'Fee pricing study', null)).toBe('Accepted. Your Claude chat holds Market sizing/Europe in EU fee study.docx and Question: eu-fees-de now.');
    const withCoding = claimTargets([cowork, coding], null, docs);
    expect(withCoding.preselected?.kind === 'session' && withCoding.preselected.session.id).toBe('ses_lea_cc');
    const none = claimTargets([signIn], null, docs);
    expect(ids(none.choices)).toEqual(['next']);
    expect(acceptOutcome(none.preselected, study)).toContain('Your next session in Fee pricing study, a chat included, adopts them with new tokens.');
    expect(acceptToast(none.preselected, docs, 'Fee pricing study', '18:42')).toBe(
      'Accepted. Market sizing/Europe in EU fee study.docx and Question: eu-fees-de are parked for your next session in Fee pricing study, until 18:42.',
    );
  });

  it('gives documents and questions to the latest chat working in their source, before a live coding session (D384)', () => {
    const pricing = {id: 'src_pricing', kind: 'documents' as const, name: 'Pricing'};
    const docs = [{...europe, source: pricing}, question];
    const inPricing = {...cowork, place: {source: pricing, part: null}};
    const elsewhere = {...claudeAi, last_seen_at: '2026-12-21T09:42:04Z', place: {source: {id: 'src_board', kind: 'documents' as const, name: 'Board papers'}, part: null}};
    const picked = claimTargets([coding, elsewhere, inPricing], null, docs);
    expect(ids(picked.choices)).toEqual(['ses_lea_cc', 'ses_lea_web', 'ses_ben_cowork']);
    expect(picked.preselected?.kind === 'session' && picked.preselected.session.id).toBe('ses_ben_cowork');
    // Path claims still go to the latest coding session, whatever source a chat works in.
    const paths = claimTargets([coding, inPricing], null, [{...users, source: pricing}]);
    expect(paths.preselected?.kind === 'session' && paths.preselected.session.id).toBe('ses_lea_cc');
  });

  // AC-261 (in part: the accept and the session holding the section): the default target is the chat, never the console
  it('keeps R35.12’s default when no chat works in the claims’ source, or the claims span sources (D384)', () => {
    const pricing = {id: 'src_pricing', kind: 'documents' as const, name: 'Pricing'};
    const board = {id: 'src_board', kind: 'documents' as const, name: 'Board papers'};
    const inBoard = {...cowork, place: {source: board, part: null}};
    const none = claimTargets([coding, inBoard], null, [{...europe, source: pricing}]);
    expect(none.preselected?.kind === 'session' && none.preselected.session.id).toBe('ses_lea_cc');
    const across = claimTargets([coding, inBoard], null, [{...europe, source: pricing}, {...section, source: board}]);
    expect(across.preselected?.kind === 'session' && across.preselected.session.id).toBe('ses_lea_cc');
  });

  it('sends a removed member’s documents to the successor’s chat working in their source, before a coding session (D384)', () => {
    const pricing = {id: 'src_pricing', kind: 'documents' as const, name: 'Pricing'};
    const inPricing = {...cowork, place: {source: pricing, part: null}};
    const docs = [{...europe, source: pricing}, question];
    const where = (claims: readonly Claim[]) => defaultDestinations(claims, [coding, inPricing]).map((one) => [one.session?.id ?? null, one.claims.map((held) => held.id)]);
    expect(where(docs)).toEqual([['ses_ben_cowork', ['clm_europe', 'clm_question']]]);
    // A git path among them keeps R35.12's default: everything goes to the coding session.
    expect(where([...docs, users])).toEqual([['ses_lea_cc', ['clm_users', 'clm_europe', 'clm_question']]]);
  });

  it('names where the claims went in the toast', () => {
    expect(acceptToast({kind: 'session', session: coding}, carried, 'Payments', null)).toBe('Accepted. Claude Code on lea-mbp holds src/api/** and docs/refunds.md now.');
    expect(acceptToast({kind: 'next'}, carried, 'Payments', '18:42')).toBe('Accepted. src/api/** and docs/refunds.md are parked for your next coding session in Payments, until 18:42.');
    expect(acceptToast({kind: 'session', session: chat}, carried, 'Payments', null)).toBe('Accepted. Your Claude chat holds src/api/** and docs/refunds.md now.');
  });

  it('names the sections of one document once, under it, where a handoff carries several', () => {
    const overview = claim({id: 'clm_overview', enforcement: 'advisory', resource: {kind: 'doc_part', document: 'rollout.docx', part: {scheme: 'heading', path: ['Rollout', 'Overview']}, branches: '**'}});
    expect(acceptToast({kind: 'session', session: chat}, [section, question, overview], 'EU fee launch', null)).toBe(
      'Accepted. Your Claude chat holds Rollout/Plan and Rollout/Overview in rollout.docx, and Question: eu-fees-de now.',
    );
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

  it('names a waiter’s section, then its document, in every sentence about the wait', () => {
    const forSection = {...section, id: 'clm_w_section', state: 'waiting', queue_position: 1, holder: holder(ben)} as Claim;
    const waits = {...facts, claims: [europe], firstWaiters: [forSection], items: [], runs: 0};
    expect(waitersBehind([forSection])).toBe('Ben Okafor keeps waiting for Rollout/Plan in rollout.docx, now behind you.');
    expect(declineLines('Ana Ruiz', false, [europe], [forSection], [], 0)).toEqual([
      'Ana’s session is not live, so Market sizing/Europe in EU fee study.docx is released, and Ben Okafor, 1st waiting, gets Rollout/Plan in rollout.docx.',
    ]);
    expect(acceptOutcome({kind: 'next'}, waits)).toContain('they expire and Ben Okafor gets Rollout/Plan in rollout.docx.');
    expect(acceptOutcome({kind: 'session', session: claudeAi}, {...waits, claims: [users]})).toContain(', and then Ben Okafor gets Rollout/Plan in rollout.docx.');
  });
});
