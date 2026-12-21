import type {DataRequest} from 'baton-ui';
import {ana, lea} from 'baton-ui/testing';
import {dataAnswer, downloadNote, exportFileName, exportStatus, latestExport, ownRequests, toApprove} from './data-requests-model';

const now = new Date('2026-12-21T09:42:00Z');
const zone = 'Europe/Madrid';
const request = (extra: Partial<DataRequest>): DataRequest => ({id: 'dtr_1', kind: 'export', member: lea, state: 'completed', due_at: '2026-12-21T09:40:00Z', created_at: '2026-12-21T08:40:00Z', ...extra});

describe('data requests model', () => {
  it('tells a ready export to download once before it is deleted', () => {
    const ready = request({completed_at: '2026-12-21T09:40:00Z', download_until: '2026-12-22T09:40:00Z'});
    const status = exportStatus(ready, now);
    expect(status.kind).toBe('ready');
    expect(dataAnswer([ready], status, now, zone)).toBe('Your copy is ready. Download it once before Dec 22, 10:40; then baton deletes it.');
    expect(downloadNote(new Date('2026-12-22T09:40:00Z'), now, zone)).toBe('until Dec 22, 10:40 (in 23 h). Downloading deletes the copy from baton.');
  });

  it('says when the copy is being prepared, was downloaded, or lapsed unused', () => {
    expect(dataAnswer([request({state: 'running'})], exportStatus(request({state: 'running'}), now), now, zone)).toBe('Preparing your copy. It is ready within 1 hour; you get an inbox notice.');
    const downloaded = request({downloaded_at: '2026-12-21T09:30:00Z', download_until: '2026-12-22T09:40:00Z'});
    expect(dataAnswer([downloaded], exportStatus(downloaded, now), now, zone)).toBe('Downloaded 10:30. baton deleted its copy; ask for a new one any time.');
    const lapsed = request({download_until: '2026-12-21T09:00:00Z'});
    expect(dataAnswer([lapsed], exportStatus(lapsed, now), now, zone)).toBe('Your copy was not downloaded within 24 hours, so baton deleted it. Ask for a new one.');
  });

  it('says when nothing was asked yet, and keeps the reader’s own requests newest first', () => {
    expect(dataAnswer([], latestExport([], now), now, zone)).toBe('You have not asked for your data yet.');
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
