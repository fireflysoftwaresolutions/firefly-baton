import type {DataRequest} from 'baton-ui';
import {ana, lea} from 'baton-ui/testing';
import {dataContext, doneOrDue, exportFileName, exportStatus, latestExport, ownRequests, toApprove} from './data-requests-model';

const now = new Date('2026-12-21T09:42:00Z');
const zone = 'Europe/Madrid';
const request = (extra: Partial<DataRequest>): DataRequest => ({id: 'dtr_1', kind: 'export', member: lea, state: 'completed', due_at: '2026-12-21T09:40:00Z', created_at: '2026-12-21T08:40:00Z', ...extra});

describe('data requests model', () => {
  it('tells a ready export to download once before it is deleted', () => {
    const ready = request({completed_at: '2026-12-21T09:40:00Z', download_until: '2026-12-22T09:40:00Z'});
    const status = exportStatus(ready, now);
    expect(status.kind).toBe('ready');
    expect(dataContext({own: [ready], status, waiting: 0, legalHold: false, organization: 'Acme'}, now, zone)).toBe('Your copy is ready to download once');
    expect(doneOrDue(ready, now, zone)).toBe('Until Dec 22, 10:40');
  });

  it('adds the erasures that wait for an admin, and leads with a legal hold', () => {
    const ready = request({completed_at: '2026-12-21T09:40:00Z', download_until: '2026-12-22T09:40:00Z'});
    const mine = request({id: 'e', kind: 'erasure', state: 'requested', due_at: '2027-01-20T09:00:00Z'});
    expect(dataContext({own: [ready], status: exportStatus(ready, now), waiting: 1, legalHold: false, organization: 'Acme'}, now, zone)).toBe('Your copy is ready to download once; 1 erasure waits for an admin');
    expect(dataContext({own: [mine], status: latestExport([mine], now), waiting: 0, legalHold: false, organization: 'Acme'}, now, zone)).toBe('Your erasure waits for an admin, due by Jan 20');
    expect(dataContext({own: [mine], status: latestExport([mine], now), waiting: 2, legalHold: true, organization: 'Acme'}, now, zone)).toBe('Acme is under a legal hold: erasures wait, copies still work');
    expect(doneOrDue(mine, now, zone)).toBe('By Jan 20');
  });

  it('says when the copy is being prepared, was downloaded, or lapsed unused', () => {
    const running = request({state: 'running'});
    const context = (one: DataRequest) => dataContext({own: [one], status: exportStatus(one, now), waiting: 0, legalHold: false, organization: 'Acme'}, now, zone);
    expect(context(running)).toBe('Your copy is being prepared, ready within 1 hour');
    expect(doneOrDue(running, now, zone)).toBe('Ready within 1 hour');
    const downloaded = request({downloaded_at: '2026-12-21T09:30:00Z', download_until: '2026-12-22T09:40:00Z'});
    expect(context(downloaded)).toBe('You downloaded your copy at 10:30; baton deleted it');
    expect(doneOrDue(downloaded, now, zone)).toBe('Downloaded 10:30');
    const lapsed = request({download_until: '2026-12-21T09:00:00Z'});
    expect(context(lapsed)).toBe('Your copy was not downloaded within 24 hours, so baton deleted it');
    expect(doneOrDue(lapsed, now, zone)).toBe('Deleted, not downloaded');
  });

  it('says a failed export could not be prepared and lets the reader ask again', () => {
    const failed = request({state: 'failed'});
    const status = exportStatus(failed, now);
    expect(status.kind).toBe('failed');
    expect(dataContext({own: [failed], status, waiting: 0, legalHold: false, organization: 'Acme'}, now, zone)).toBe('baton could not prepare your copy; ask for a new one');
    expect(doneOrDue(failed, now, zone)).toBe('Could not be prepared');
    const erasure = request({id: 'e', kind: 'erasure', state: 'approved', due_at: '2027-01-20T09:00:00Z', created_at: '2026-12-20T08:40:00Z'});
    expect(dataContext({own: [failed, erasure], status, waiting: 0, legalHold: false, organization: 'Acme'}, now, zone)).toBe('baton could not prepare your copy; ask for a new one; your erasure is approved, due by Jan 20');
  });

  it('says when nothing was asked yet, and keeps the reader’s own requests newest first', () => {
    expect(dataContext({own: [], status: latestExport([], now), waiting: 0, legalHold: false, organization: 'Acme'}, now, zone)).toBe('You have not asked for your data yet');
    expect(dataContext({own: [], status: latestExport([], now), waiting: 1, legalHold: false, organization: 'Acme'}, now, zone)).toBe('You have not asked for your data yet; 1 erasure waits for an admin');
    const all = [request({id: 'a', created_at: '2026-12-20T09:00:00Z'}), request({id: 'b', created_at: '2026-12-21T09:00:00Z'}), request({id: 'c', member: ana})];
    expect(ownRequests(all, lea.id).map((one) => one.id)).toEqual(['b', 'a']);
  });

  it('lists only other members’ erasures that wait for an admin, the soonest due first', () => {
    const all = [
      request({id: 'late', kind: 'erasure', state: 'requested', member: ana, due_at: '2027-01-20T09:00:00Z'}),
      request({id: 'soon', kind: 'erasure', state: 'requested', member: ana, due_at: '2027-01-18T09:00:00Z'}),
      request({id: 'mine', kind: 'erasure', state: 'requested', member: lea}),
      request({id: 'done', kind: 'erasure', state: 'approved', member: ana}),
    ];
    expect(toApprove(all, lea.id).map((one) => one.id)).toEqual(['soon', 'late']);
  });

  it('names the downloaded file after the organization and the day', () => {
    expect(exportFileName('Acme Corp', now)).toBe('baton-data-acme-corp-2026-12-21.json');
  });
});
