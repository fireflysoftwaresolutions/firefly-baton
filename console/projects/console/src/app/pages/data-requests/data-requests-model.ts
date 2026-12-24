import {absoluteTime, type DataRequest} from 'baton-ui';

/** Where the reader's latest export stands, which decides the page's answer and the export row's line. */
export type ExportStatus =
  | {readonly kind: 'none'}
  | {readonly kind: 'preparing'; readonly request: DataRequest}
  | {readonly kind: 'ready'; readonly request: DataRequest; readonly until: Date}
  | {readonly kind: 'downloaded'; readonly request: DataRequest; readonly at: Date}
  | {readonly kind: 'lapsed'; readonly request: DataRequest}
  | {readonly kind: 'refused'; readonly request: DataRequest}
  /** The export failed 5 passes in a row (D647): final, so the reader may ask for a new copy. */
  | {readonly kind: 'failed'; readonly request: DataRequest};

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
  if (request.state === 'failed') return {kind: 'failed', request};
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

const day = (at: Date, now: Date, zone: string) => absoluteTime(at, now, zone).replace(/, \d\d:\d\d$/, '');

/** The Done or due cell of a request: "Until Dec 22, 10:40", "Ready within 1 hour", "By Jan 20". */
export function doneOrDue(request: DataRequest, now: Date, zone: string): string {
  if (request.kind === 'export') {
    const status = exportStatus(request, now);
    switch (status.kind) {
      case 'ready':
        return `Until ${absoluteTime(status.until, now, zone)}`;
      case 'preparing':
        return 'Ready within 1 hour';
      case 'downloaded':
        return `Downloaded ${absoluteTime(status.at, now, zone)}`;
      case 'lapsed':
        return 'Deleted, not downloaded';
      case 'failed':
        return 'Could not be prepared';
      default:
        return 'Refused';
    }
  }
  if (request.state === 'refused') return 'Refused; the reason is in your inbox';
  if (request.state === 'completed') return request.completed_at ? `Done ${day(new Date(request.completed_at), now, zone)}` : 'Done';
  return `By ${day(new Date(request.due_at), now, zone)}`;
}

export interface DataContext {
  readonly own: readonly DataRequest[];
  readonly status: ExportStatus;
  /** Erasures of other members waiting for this admin. */
  readonly waiting: number;
  readonly legalHold: boolean;
  readonly organization: string;
}

/** The page's context line: the copy first, then what waits for an admin ("Your copy is ready to download once; 1 erasure waits for an admin"). */
export function dataContext(context: DataContext, now: Date, zone: string): string {
  if (context.legalHold) return `${context.organization} is under a legal hold: erasures wait, copies still work`;
  const waiting = context.waiting ? `${context.waiting} ${context.waiting === 1 ? 'erasure waits' : 'erasures wait'} for an admin` : null;
  const parts: string[] = [];
  switch (context.status.kind) {
    case 'ready':
      parts.push('Your copy is ready to download once');
      break;
    case 'preparing':
      parts.push('Your copy is being prepared, ready within 1 hour');
      break;
    case 'downloaded':
      parts.push(`You downloaded your copy at ${absoluteTime(context.status.at, now, zone)}; baton deleted it`);
      break;
    case 'lapsed':
      parts.push('Your copy was not downloaded within 24 hours, so baton deleted it');
      break;
    case 'failed':
      parts.push('baton could not prepare your copy; ask for a new one');
      break;
  }
  const erasure = context.own.find((request) => request.kind === 'erasure' && ['requested', 'approved', 'running'].includes(request.state));
  if (erasure) {
    const due = `due by ${day(new Date(erasure.due_at), now, zone)}`;
    parts.push(`${parts.length ? 'your' : 'Your'} erasure ${erasure.state === 'requested' ? 'waits for an admin' : 'is approved'}, ${due}`);
  }
  if (!parts.length && !context.own.length) parts.push('You have not asked for your data yet');
  if (waiting) parts.push(waiting);
  return parts.length ? parts.join('; ') : 'Your requests, newest first';
}

/** A file name for the downloaded export: baton-data-acme-2026-12-21.json. */
export function exportFileName(organization: string, at: Date): string {
  const day = at.toISOString().slice(0, 10);
  return `baton-data-${organization.toLowerCase().replace(/[^a-z0-9]+/g, '-')}-${day}.json`;
}
