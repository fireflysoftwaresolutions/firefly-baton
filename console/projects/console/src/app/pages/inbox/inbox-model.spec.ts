import type {Claim, InboxItem} from 'baton-ui';
import {claim} from 'baton-ui/testing';
import {askedToTake, decisionTitle, handoffTitle, inboxAnswer, isWaiting, lessonsLine, releasedLine, sortRows, waitTitle, type InboxRowView} from './inbox-model';

const zone = 'Europe/Madrid';
const now = new Date('2026-12-21T09:42:05Z');
const item = (id: string, kind: InboxItem['kind'], created = '2026-12-21T09:00:00Z'): InboxItem => ({id, kind, ref: id, summary: id, created_at: created, actions: []});
const row = (id: string, kind: InboxItem['kind'], due: string | null, who: string, noun: string, waiting = true, created?: string): InboxRowView => ({
  item: item(id, kind, created),
  waiting,
  facts: {who, due, dueWord: noun === 'handoff' ? 'expires' : 'due', label: kind, noun},
});

describe('the title of a row, from its record (console.md, Inbox), never the server’s summary', () => {
  const pricing = 'https://acme.sharepoint.com/sites/pricing';
  const europe = claim({id: 'clm_europe', resource: {kind: 'doc_part', document: 'EU fee study.docx', uri: `${pricing}/EU fee study.docx`, part: {scheme: 'heading', path: ['Market sizing', 'Europe'], label: 'Market sizing/Europe'}, branches: '**'}});
  const question = claim({id: 'clm_question', resource: {kind: 'named', named: 'question:eu-fees-de', branches: '**'}});
  const fees = claim({id: 'clm_fees', resource: {kind: 'doc_part', document: 'EU fee report.docx', uri: `${pricing}/EU fee report.docx`, part: {scheme: 'heading', path: ['3 Fees by country'], label: '3 Fees by country'}, branches: '**'}});

  it('names a handoff by who sent it and its work, else its parts by their claim labels (AC-466)', () => {
    expect(handoffTitle('Lea Park', [], [europe, question])).toBe('Handoff from Lea Park: EU fee study.docx › Market sizing/Europe and Question: eu-fees-de');
    expect(handoffTitle('Ana Ruiz', ['Refunds API'], [europe])).toBe('Handoff from Ana Ruiz: Refunds API');
    expect(handoffTitle('Ana Ruiz', ['Refunds API', 'Partial refunds', 'Refund rounding'], [])).toBe('Handoff from Ana Ruiz: Refunds API and 2 more items');
    expect(handoffTitle(null, [], [])).toBe('Handoff from someone');
  });

  it('names who waits for a claim of the reader’s by first name and the part, as Needs you does', () => {
    expect(waitTitle('Ben Okafor', fees)).toBe('Ben waits for 3 Fees by country');
    expect(waitTitle(null, fees)).toBe('Someone waits for 3 Fees by country');
  });

  it('names a decision by its question, its first letter upper case', () => {
    expect(decisionTitle('include NL in the summary?')).toBe('Include NL in the summary?');
  });
});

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
    // In the server's order (D196), the first ask is who waits on the reader now, said since when.
    const waits = {...waiting[0], item: {...waiting[0].item, summary: 'Ben waits for 3 Fees by country', waiting_since: '2026-12-21T09:31:00Z'}};
    expect(inboxAnswer([waits, ...waiting], now, zone)).toBe('3 things wait for you; Ben has waited for 3 Fees by country since 10:31');
    expect(inboxAnswer([], now, zone)).toBe('Nothing waits for you');
  });
});

describe('what waits for the reader', () => {
  const item = (kind: InboxItem['kind'], ref: string) => ({id: 'inb_1', kind, ref, summary: 'x', created_at: '2026-12-21T09:00:00Z', actions: ['open']}) as InboxItem;

  it('counts the lessons to confirm as waiting (D69), and other notices as information', () => {
    expect(isWaiting(item('notice', 'lessons:prj_eu_fee_launch'))).toBe(true);
    expect(isWaiting(item('notice', 'policy:prj_eu_fee_launch'))).toBe(false);
    // An import placeholder waits for an admin to merge it.
    expect(isWaiting(item('notice', 'placeholder:mbr_placeholder_ana'))).toBe(true);
    expect(isWaiting(item('request', 'req_1'))).toBe(true);
  });
});

describe('one name for a request to take work', () => {
  it('says who asks to take, as every screen does (console.md, Names)', () => {
    expect(askedToTake('Asked to take Source review for FR fees', 'Ana Ruiz')).toBe('Ana asks to take Source review for FR fees');
    expect(askedToTake('Asked to take Source review for FR fees', null)).toBe('Someone asks to take Source review for FR fees');
    expect(askedToTake('Cara Lind asks you to hand over src/ledger/export.py.', 'Cara Lind')).toBe('Cara Lind asks you to hand over src/ledger/export.py.');
  });
});

describe('a handoff whose claims were released before it was answered (D323, D356)', () => {
  const states = (...list: Claim['state'][]) => list.map((state, index) => claim({id: `clm_${index}`, state}));

  it('counts the released claims of all it carried, and says the work and the context stay', () => {
    expect(releasedLine(states('released', 'released', 'granted', 'granted', 'granted', 'granted', 'granted'))).toBe('2 of 7 claims released; the work and the context stay');
    expect(releasedLine(states('released', 'released', 'released'))).toBe('All 3 claims released; the work and the context stay');
    expect(releasedLine(states('released'))).toBe('Its claim was released; the work and the context stay');
  });

  it('says nothing while every claim is still carried', () => {
    expect(releasedLine(states('granted', 'granted'))).toBeNull();
    expect(releasedLine([])).toBeNull();
  });

  describe('lessonsLine', () => {
    const by = (id: string, name: string, imported = false) => ({recorded_by: id, author_label: name, recorded_trust: imported ? ('imported' as const) : ('mcp_device' as const), imported});

    it('names each author’s agents, the reader’s last as “your”', () => {
      expect(lessonsLine([by('mbr_ben', 'Ben Okafor'), by('mbr_ana', 'Ana Ruiz'), by('mbr_lea', 'Lea Park'), by('mbr_ana', 'Ana Ruiz')], [], 'mbr_lea')).toBe('From Ana’s, Ben’s and your agents');
      expect(lessonsLine([by('mbr_lea', 'Lea Park')], [], 'mbr_lea')).toBe('From your agent');
    });

    it('counts the agents beside the import, so the line stays short and names no import placeholder', () => {
      expect(lessonsLine([by('mbr_ben', 'Ben Okafor'), by('mbr_ana', 'Ana Ruiz'), by('mbr_lea', 'Lea Park')], [by('mbr_ph', 'ana@old-mac', true)], 'mbr_lea')).toBe('From 3 agents and the import');
      expect(lessonsLine([by('mbr_ben', 'Ben Okafor')], [by('mbr_ph', 'ana@old-mac', true)], 'mbr_lea')).toBe('From Ben’s agent and the import');
      expect(lessonsLine([], [by('mbr_ph', 'ana@old-mac', true)], 'mbr_lea')).toBe('From the import');
      expect(lessonsLine([], [], 'mbr_lea')).toBeNull();
    });
  });
});
