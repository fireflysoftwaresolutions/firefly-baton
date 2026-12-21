import type {AccountingTime, WorkItem} from 'baton-ui';
import {changeWords, closedLine, criteriaSummary, criterionParts, lockLine, minutesShort, spentLine, typeWord} from './item-model';

const now = new Date('2026-12-21T10:42:00+01:00');
const zone = 'Europe/Madrid';
const lock: WorkItem['lock'] = {claim: 'clm_lock', holder: {id: 'mbr_ana', display_name: 'Ana Ruiz'}, linked_branch: 'feat/refunds', lease_end: {at: '2026-12-21T17:02:00Z', seconds_remaining: 26_000}};
const time = (extra: Partial<AccountingTime>): AccountingTime => ({scope: {kind: 'item', id: 'T-1'}, from: '2026-12-01T00:00:00Z', to: '2026-12-21T00:00:00Z', ...extra});

describe('item model', () => {
  it('says who holds the lock, on which branch, how it renews and when it lapses', () => {
    expect(lockLine({lock}, 'mbr_lea', now, zone)).toBe('Locked by Ana Ruiz on feat/refunds. It renews while Ana works on it and lapses at 18:02 if no session works there.');
    expect(lockLine({lock}, 'mbr_ana', now, zone)).toBe('You hold the lock on feat/refunds. It renews while you work on it and lapses at 18:02 if no session works there.');
    expect(lockLine({lock: null}, 'mbr_ana', now, zone)).toBeNull();
  });

  it('keeps spent time private under 3 people and adds the reader’s own time', () => {
    expect(spentLine(time({contributors: 2, wall_minutes: 300, suppressed: 'fewer than 3 people'}), 80)).toBe('fewer than 3 people (your time: 1 h 20)');
    expect(spentLine(time({contributors: 4, wall_minutes: 410}), null)).toBe('6 h 50');
    expect(spentLine(time({contributors: 1}), null)).toBe('fewer than 3 people');
    expect(spentLine(null, null)).toBeNull();
  });

  it('writes minutes short', () => {
    expect([45, 60, 80, 360].map(minutesShort)).toEqual(['45 min', '1 h', '1 h 20', '6 h']);
  });

  it('counts the criteria that are done and links requirement anchors to their plan', () => {
    expect(criteriaSummary([{text: {text: 'a', author: null}, checked: true}, {text: {text: 'b', author: null}, checked: false}])).toBe('1 of 2 done.');
    expect(criterionParts('Refund amounts keep the original currency (P-ii8hmdz02jjq#R4.3)')).toEqual([
      {kind: 'text', text: 'Refund amounts keep the original currency ('},
      {kind: 'requirement', plan: 'P-ii8hmdz02jjq', anchor: 'R4.3', text: 'P-ii8hmdz02jjq#R4.3'},
      {kind: 'text', text: ')'},
    ]);
    expect(criterionParts('Covers AC-12 in P-ii8hmdz02jjq#AC-12')[1]).toEqual({kind: 'requirement', plan: 'P-ii8hmdz02jjq', anchor: 'AC-12', text: 'P-ii8hmdz02jjq#AC-12'});
  });

  it('says when and by whom an item closed', () => {
    expect(closedLine({state: 'done', closed_at: '2026-12-20T15:40:00Z', closed_by: {id: 'mbr_lea', display_name: 'Lea Park'}}, now, zone)).toBe('Closed Dec 20 by Lea Park.');
    expect(closedLine({state: 'in_progress', closed_at: null, closed_by: null}, now, zone)).toBeNull();
  });

  it('names built-in types and writes an organization’s own type key as words', () => {
    expect(typeWord('feature')).toBe('Feature');
    expect(typeWord('deliverable')).toBe('Deliverable');
    expect(typeWord('legal_review')).toBe('Legal review');
  });

  it('puts a changelog change in words', () => {
    expect(changeWords({type: 'item.transitioned', change: {from: 'in_progress', to: 'in_review'} as never})).toBe('Moved from In progress to In review');
    expect(changeWords({type: 'item.changed', change: {changed: ['title', 'due_date']} as never})).toBe('Changed: title, due date');
    expect(changeWords({type: 'item.created', change: {} as never})).toBe('Created');
  });
});
