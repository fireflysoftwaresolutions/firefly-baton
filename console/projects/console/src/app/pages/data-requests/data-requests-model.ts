import {absoluteTime, relativeTime, type DataRequest} from 'baton-ui';

/** Where the reader's latest export stands, which decides the page's answer and the export row's line. */
export type ExportStatus =
  | {readonly kind: 'none'}
  | {readonly kind: 'preparing'; readonly request: DataRequest}
  | {readonly kind: 'ready'; readonly request: DataRequest; readonly until: Date}
  | {readonly kind: 'downloaded'; readonly request: DataRequest; readonly at: Date}
  | {readonly kind: 'lapsed'; readonly request: DataRequest}
  | {readonly kind: 'refused'; readonly request: DataRequest};

const newestFirst = (a: DataRequest, b: DataRequest) => b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id);

/** The reader's own requests, newest first. */
export function ownRequests(requests: readonly DataRequest[], readerId: string | null): DataRequest[] {
  return requests.filter((request) => request.member.id === readerId).sort(newestFirst);
}

/** Erasures of other members that wait for an admin, the oldest due first. */
export function toApprove(requests: readonly DataRequest[], readerId: string | null): DataRequest[] {
  return requests
    .filter((request) => request.kind === 'erasure' && request.state === 'requested' && request.member.id !== readerId)
    .sort((a, b) => a.due_at.localeCompare(b.due_at) || a.id.localeCompare(b.id));
}

/** The status of one export request at `now`. */
export function exportStatus(request: DataRequest, now: Date): ExportStatus {
  if (request.state === 'refused') return {kind: 'refused', request};
  if (request.state !== 'completed') return {kind: 'preparing', request};
  if (request.downloaded_at) return {kind: 'downloaded', request, at: new Date(request.downloaded_at)};
  const until = request.download_until ? new Date(request.download_until) : null;
  if (!until || until.getTime() <= now.getTime()) return {kind: 'lapsed', request};
  return {kind: 'ready', request, until};
}

/** The latest export's status, or none. */
export function latestExport(own: readonly DataRequest[], now: Date): ExportStatus {
  const latest = own.find((request) => request.kind === 'export');
  return latest ? exportStatus(latest, now) : {kind: 'none'};
}

/** The sentence that answers the page's question for the reader's export (console.md, Data requests). */
export function exportSentence(status: ExportStatus, now: Date, zone: string): string | null {
  switch (status.kind) {
    case 'preparing':
      return 'Preparing your copy. It is ready within 1 hour; you get an inbox notice.';
    case 'ready':
      return `Your copy is ready. Download it once before ${absoluteTime(status.until, now, zone)}; then baton deletes it.`;
    case 'downloaded':
      return `Downloaded ${absoluteTime(status.at, now, zone)}. baton deleted its copy; ask for a new one any time.`;
    case 'lapsed':
      return 'Your copy was not downloaded within 24 hours, so baton deleted it. Ask for a new one.';
    default:
      return null;
  }
}

/** "until Dec 22, 09:40 (in 23 h). Downloading deletes the copy from baton." */
export function downloadNote(until: Date, now: Date, zone: string): string {
  return `until ${absoluteTime(until, now, zone)} (${relativeTime(until, now)}). Downloading deletes the copy from baton.`;
}

/** The answer of the page: the export when there is one to tell about, otherwise the reader's requests. */
export function dataAnswer(own: readonly DataRequest[], status: ExportStatus, now: Date, zone: string): string {
  const exportLine = exportSentence(status, now, zone);
  if (exportLine) return exportLine;
  if (!own.length) return 'You have not asked for your data yet.';
  const erasure = own.find((request) => request.kind === 'erasure');
  if (erasure?.state === 'requested') return `Your erasure request waits for an admin. It is due ${absoluteTime(new Date(erasure.due_at), now, zone)}.`;
  if (erasure?.state === 'approved' || erasure?.state === 'running') return `Your erasure is approved. It runs by ${absoluteTime(new Date(erasure.due_at), now, zone)}.`;
  return 'Your requests are below, newest first.';
}

/** A file name for the downloaded export: baton-data-acme-2026-12-21.json. */
export function exportFileName(organization: string, at: Date): string {
  const day = at.toISOString().slice(0, 10);
  return `baton-data-${organization.toLowerCase().replace(/[^a-z0-9]+/g, '-')}-${day}.json`;
}
