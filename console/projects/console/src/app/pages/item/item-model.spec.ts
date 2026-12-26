import type {WorkItem} from 'baton-ui';
import {changeWords, closedLine, criteriaSummary, criterionParts, lockLine, minutesShort, spentLine, typeWord} from './item-model';

const now = new Date('2026-12-21T10:42:00+01:00');
const zone = 'Europe/Madrid';
const lock: WorkItem['lock'] = {claim: 'clm_lock', holder: {id: 'mbr_ana', display_name: 'Ana Ruiz'}, linked_branch: 'feat/refunds', lease_end: {at: '2026-12-21T17:02:00Z', seconds_remaining: 26_000}};

describe('item model', () => {
  it('says who holds the lock, on which branch, and when it lapses unless they keep working, in one short line', () => {
    expect(lockLine({lock}, 'mbr_lea', now, zone)).toBe('Locked by Ana Ruiz on feat/refunds; it lapses at 18:02 unless Ana keeps working');
    expect(lockLine({lock}, 'mbr_ana', now, zone)).toBe('You hold the lock on feat/refunds; it lapses at 18:02 unless you keep working');
    expect(lockLine({lock: null}, 'mbr_ana', now, zone)).toBeNull();
  });

  it('writes the spent time the item read gives: the number alone, Not shown yet when held back, None yet with none', () => {
    expect(spentLine({spent_minutes: 410})).toBe('6 h 50');
    expect(spentLine({spent_minutes: 45})).toBe('45 min');
    expect(spentLine({spent_minutes: null})).toBe('Not shown yet');
    expect(spentLine({spent_minutes: 0})).toBe('None yet');
    expect(spentLine({})).toBe('None yet');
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
