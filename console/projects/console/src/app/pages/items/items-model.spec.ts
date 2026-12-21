import type {WorkItem} from 'baton-ui';
import {dateLabel, isBlocked, itemsAnswer, newestClosedFirst, sortItems, withHierarchy} from './items-model';

const item = (id: string, extra: Partial<WorkItem> = {}): WorkItem => ({
  id,
  type: 'task',
  title: id,
  state: 'ready',
  bucket: 'now',
  priority: 'normal',
  criteria: [],
  allowed_transitions: [],
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-01T09:00:00Z',
  version: 1,
  ...extra,
});

describe('items model', () => {
  it('answers with the counts listed: blocked items and those waiting for review', () => {
    const items = [item('T-1', {state: 'in_progress'}), item('T-2', {state: 'blocked'}), item('T-3', {state: 'in_review'}), item('T-4'), item('T-5')];
    expect(itemsAnswer(items, 'now', 'Payments', false, true)).toBe('5 items in Now. 1 is blocked; 1 waits for review.');
    const more = [...items, item('T-6', {state: 'in_review'}), item('T-7', {blocked_by_open: ['T-9']})];
    expect(itemsAnswer(more, 'now', 'Payments', false, true)).toBe('7 items in Now. 2 are blocked; 2 are waiting for review.');
    expect(itemsAnswer([item('T-1')], 'next', 'Payments', false, true)).toBe('1 item in Next. Nothing is blocked.');
  });

  it('says when a bucket, the project or the filters have nothing', () => {
    expect(itemsAnswer([], 'now', 'Payments', false, true)).toBe('Nothing in Now.');
    expect(itemsAnswer([], 'now', 'Payments', false, false)).toBe('No work items in Payments yet.');
    expect(itemsAnswer([], 'now', 'Payments', true, true)).toBe('No items match these filters.');
    expect(itemsAnswer([item('T-1', {state: 'done'})], 'done', 'Payments', false, true)).toBe('1 item closed in Payments, newest first.');
  });

  it('counts an open blocker as blocked', () => {
    expect(isBlocked(item('T-1', {blocked_by_open: ['T-2']}))).toBe(true);
    expect(isBlocked(item('T-1', {blocked_by_open: []}))).toBe(false);
  });

  it('puts children under their parent when the parent is listed, and keeps the server order otherwise', () => {
    const rows = withHierarchy([item('T-1'), item('T-3', {parent: 'T-9'}), item('T-2', {parent: 'T-1'}), item('T-4')]);
    expect(rows.map((row) => [row.item.id, row.child])).toEqual([['T-1', false], ['T-2', true], ['T-3', false], ['T-4', false]]);
  });

  it('sorts by a column in either direction, with missing values last', () => {
    const items = [item('T-2', {due_date: '2026-12-30'}), item('T-10', {due_date: null}), item('T-1', {due_date: '2026-12-23'})];
    expect(sortItems(items, 'id', 'ascending').map((one) => one.id)).toEqual(['T-1', 'T-2', 'T-10']);
    expect(sortItems(items, 'due', 'ascending').map((one) => one.id)).toEqual(['T-1', 'T-2', 'T-10']);
    expect(sortItems(items, 'due', 'descending').map((one) => one.id)).toEqual(['T-10', 'T-2', 'T-1']);
  });

  it('lists closed items newest first', () => {
    const closed = newestClosedFirst([item('T-1', {closed_at: '2026-12-10T09:00:00Z'}), item('T-2', {closed_at: '2026-12-20T09:00:00Z'})]);
    expect(closed.map((one) => one.id)).toEqual(['T-2', 'T-1']);
  });
});

describe('dateLabel', () => {
  it('writes a due date without a time, with the year only beyond a year from now', () => {
    const now = new Date('2026-12-21T10:42:00+01:00');
    expect(dateLabel('2026-12-23', now)).toBe('Dec 23');
    expect(dateLabel('2027-01-30', now)).toBe('Jan 30');
    expect(dateLabel('2028-02-01', now)).toBe('Feb 1, 2028');
  });
});
