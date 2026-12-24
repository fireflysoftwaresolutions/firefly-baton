import {count, documentName, listOf, possessive, type Board, type Claim, type MemberRef, type Milestone, type ProjectGrant, type Source, type Team} from 'baton-ui';

const MONTH: Intl.DateTimeFormatOptions = {month: 'short', day: 'numeric', timeZone: 'UTC'};

/** "Europe/Madrid" → "Madrid", "America/New_York" → "New York". */
export function zoneWord(zone: string | null | undefined): string {
  if (!zone) return 'UTC';
  return (zone.split('/').at(-1) ?? zone).replace(/_/g, ' ');
}

/** The calendar day it is in a zone, as YYYY-MM-DD. */
function dayIn(date: Date, zone: string): string {
  const parts = new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'}).formatToParts(date);
  const get = (type: string) => parts.find((part) => part.type === type)?.value ?? '';
  return `${get('year')}-${get('month')}-${get('day')}`;
}

const utcDay = (day: string) => Date.UTC(Number(day.slice(0, 4)), Number(day.slice(5, 7)) - 1, Number(day.slice(8, 10)));

/** "Jan 15" from a date with no time zone. */
export function dateWords(day: string): string {
  return new Date(utcDay(day)).toLocaleDateString('en-US', MONTH);
}

/**
 * A due date in the project's time zone (R58.7): "Jan 15, in 25 days", "Dec 22, tomorrow", "Dec 20, 1 day ago"; to a
 * reader in another zone "Jan 15 (Madrid)", because the day ends at another hour for them.
 */
export function dueWords(due: string, now: Date, readerZone: string, projectZone: string): string {
  if (readerZone !== projectZone) return `${dateWords(due)} (${zoneWord(projectZone)})`;
  const days = Math.round((utcDay(due) - utcDay(dayIn(now, projectZone))) / 86_400_000);
  const when = days === 0 ? 'today' : days === 1 ? 'tomorrow' : days > 1 ? `in ${days} days` : `${count(-days, 'day')} ago`;
  return `${dateWords(due)}, ${when}`;
}

/** How many hours a zone is ahead of another at a moment: 6 for Madrid against New York in December. */
function hoursAhead(zone: string, of: string, at: Date): number {
  const offset = (name: string) => {
    const parts = new Intl.DateTimeFormat('en-US', {timeZone: name, timeZoneName: 'longOffset'}).formatToParts(at).find((part) => part.type === 'timeZoneName')?.value ?? 'GMT';
    const match = /GMT([+-])(\d{2}):(\d{2})/.exec(parts);
    return match ? (match[1] === '-' ? -1 : 1) * (Number(match[2]) + Number(match[3]) / 60) : 0;
  };
  return offset(zone) - offset(of);
}

/** "2 open milestones, the next due Jan 15 in Madrid time". */
export function milestonesContext(milestones: readonly Milestone[], now: Date, readerZone: string, projectZone: string): string {
  const open = milestones.filter((one) => one.state === 'open');
  if (!milestones.length) return 'No milestones yet';
  if (!open.length) return `No open milestone; ${count(milestones.length, 'milestone')} closed`;
  const base = count(open.length, 'open milestone');
  if (readerZone !== projectZone) {
    const ahead = hoursAhead(projectZone, readerZone, now);
    const relation = ahead === 0 ? 'the same hour as you' : `${count(Math.abs(ahead), 'hour')} ${ahead > 0 ? 'ahead of' : 'behind'} you`;
    return `${base}; dates fall due in ${zoneWord(projectZone)} time, ${relation}`;
  }
  const next = open.filter((one) => one.due_date).sort((a, b) => (a.due_date ?? '').localeCompare(b.due_date ?? ''))[0];
  return next?.due_date ? `${base}, the next due ${dateWords(next.due_date)} in ${zoneWord(projectZone)} time` : base;
}

const LIBRARY = {sharepoint: 'SharePoint library', onedrive: 'OneDrive library', google_drive: 'Google Drive folder', confluence: 'Confluence space', notion: 'Notion workspace'};
const DATASET = {bigquery: 'BigQuery dataset', postgresql: 'PostgreSQL dataset', snowflake: 'Snowflake dataset', s3: 'S3 dataset', gcs: 'Cloud Storage dataset'};

/** Each kind of place in words (console.md, Sources); a repository is one kind among others. */
export function sourceKindWords(source: Pick<Source, 'kind' | 'provider' | 'normalized_url' | 'corpus_version'>): string {
  switch (source.kind) {
    case 'documents':
      return (LIBRARY as Record<string, string>)[source.provider ?? ''] ?? 'Document library';
    case 'corpus':
      return source.corpus_version ? `Research corpus, version ${source.corpus_version}` : 'Research corpus';
    case 'dataset':
      return (DATASET as Record<string, string>)[source.provider ?? ''] ?? 'Dataset';
    case 'folder':
      return 'Watched folder';
    case 'git':
      return source.normalized_url.startsWith('github.com/') ? 'GitHub repository' : source.normalized_url.startsWith('gitlab') ? 'GitLab repository' : 'Repository';
    default:
      return 'Web address';
  }
}

/** Whether a claim is on a part of this source. */
export function claimInSource(claim: Pick<Claim, 'resource'>, source: Pick<Source, 'id' | 'kind' | 'normalized_url' | 'display_url'>): boolean {
  const resource = claim.resource;
  switch (resource.kind) {
    case 'path':
      return resource.source === source.id;
    case 'doc':
    case 'doc_part':
      return source.kind === 'documents' && !!resource.uri && resource.uri.includes(source.normalized_url);
    case 'dataset':
      return source.kind === 'dataset' && !!resource.dataset && `${resource.dataset.namespace}.${resource.dataset.name}`.includes(source.display_url.replace(/^.*\//, ''));
    case 'named':
      return source.kind === 'corpus';
    default:
      return false;
  }
}

const NAMED: Record<string, [string, string]> = {question: ['question', 'questions'], topic: ['topic', 'topics'], finding: ['finding', 'findings']};

/** What of a source is claimed now: "2 sections of EU fee report.docx", "1 question, 1 topic", "1 path, src/fees/caps/**". */
export function claimedNowWords(claims: readonly Claim[], source: Pick<Source, 'id' | 'kind' | 'normalized_url' | 'display_url'>): string {
  const held = claims.filter((claim) => claim.state === 'granted' && claimInSource(claim, source));
  if (!held.length) return 'Nothing';
  const parts = held.filter((claim) => claim.resource.kind === 'doc_part');
  if (parts.length) {
    const documents = [...new Set(parts.map((claim) => documentName(claim.resource)))];
    return `${count(parts.length, 'section')} of ${listOf(documents)}`;
  }
  const named = held.filter((claim) => claim.resource.kind === 'named');
  if (named.length) {
    const tally = new Map<string, number>();
    for (const claim of named) {
      const kind = (claim.resource.named ?? '').split(':')[0];
      tally.set(kind, (tally.get(kind) ?? 0) + 1);
    }
    return [...tally].map(([kind, amount]) => count(amount, ...(NAMED[kind] ?? ['named part', 'named parts']))).join(', ');
  }
  if (held.some((claim) => claim.resource.kind === 'dataset')) return held.some((claim) => claim.resource.dataset?.partition?.length) ? count(held.length, 'partition') : 'The whole table';
  const patterns = held.flatMap((claim) => claim.resource.patterns ?? []);
  return `${count(patterns.length, 'path')}, ${patterns.slice(0, 2).join(', ')}${patterns.length > 2 ? ` and ${patterns.length - 2} more` : ''}`;
}

/** "5 sources; 4 of their parts are claimed now". */
export function sourcesContext(sources: number, claimedParts: number): string {
  if (!sources) return 'No source yet, so nothing can be claimed';
  const base = count(sources, 'source');
  if (!claimedParts) return `${base}; nothing in ${sources === 1 ? 'it' : 'them'} is claimed now`;
  return `${base}; ${claimedParts} of their parts ${claimedParts === 1 ? 'is' : 'are'} claimed now`;
}

export interface MemberRow {
  readonly member: MemberRef;
  readonly role: 'Maintainer' | 'Contributor' | 'Viewer';
  /** Where the role comes from: "Lead of the Payments team", "Grant by Lea Park on Dec 3". */
  readonly from: string;
  readonly grant: boolean;
}

/** Who may work in a project and where each role comes from (R58.8): the owning team, then grants, in name order. */
export function memberRows(team: Pick<Team, 'name' | 'members'> | null, grants: readonly ProjectGrant[]): MemberRow[] {
  const rows = new Map<string, MemberRow>();
  for (const one of team?.members ?? []) {
    const role = one.role === 'lead' ? 'Maintainer' : one.role === 'viewer' ? 'Viewer' : 'Contributor';
    const from = one.role === 'lead' ? `Lead of the ${team?.name} team` : one.role === 'viewer' ? `Member of the ${team?.name} team, as a viewer` : `Member of the ${team?.name} team`;
    rows.set(one.member.id, {member: one.member, role, from, grant: false});
  }
  for (const grant of grants) {
    if (rows.get(grant.member.id)?.role === 'Maintainer') continue;
    const by = grant.granted_by ? `Grant by ${grant.granted_by.display_name}` : 'Grant';
    const why = grant.reason?.text ? `: “${grant.reason.text}”` : grant.granted_at ? ` on ${new Date(grant.granted_at).toLocaleDateString('en-US', MONTH)}` : '';
    rows.set(grant.member.id, {member: grant.member, role: grant.role === 'maintainer' ? 'Maintainer' : grant.role === 'viewer' ? 'Viewer' : 'Contributor', from: `${by}${why}`, grant: true});
  }
  return [...rows.values()].sort((a, b) => a.member.display_name.localeCompare(b.member.display_name));
}

/** "6 people may work here: 4 from the Payments team, 2 by a grant". */
export function membersContext(rows: readonly MemberRow[], team: string): string {
  const granted = rows.filter((row) => row.grant).length;
  const base = `${count(rows.length, 'person', 'people')} may work here`;
  const parts = [rows.length - granted ? `${rows.length - granted} from the ${team} team` : null, granted ? `${granted} by a grant` : null].filter(Boolean);
  return parts.length ? `${base}: ${parts.join(', ')}` : base;
}

/** One sentence of At risk: the item it names (a link), then the rest. */
export interface RiskLine {
  readonly item: string | null;
  readonly rest: string;
}

/** What puts the project at risk, from the work board: blocked work, overdue work, and columns over their limit. */
export function atRisk(board: Pick<Board, 'columns' | 'lanes'>): RiskLine[] {
  const cards = board.lanes.flatMap((lane) => lane.cells.flatMap((cell) => cell.cards));
  const titles = new Map(cards.map((card) => [card.id, card.title]));
  const lines: RiskLine[] = [];
  for (const card of cards.filter((one) => one.state === 'blocked')) {
    const by = (card.blocked_by ?? []).map((id) => titles.get(id) ?? id);
    lines.push({item: card.title, rest: ` is blocked${by.length ? ` by ${listOf(by)}` : ''}${card.due_date ? `, due ${dateWords(card.due_date)}` : ''}.`});
  }
  for (const card of cards.filter((one) => one.overdue && one.state !== 'blocked')) lines.push({item: card.title, rest: card.due_date ? ` was due ${dateWords(card.due_date)}.` : ' is overdue.'});
  // Due after its milestone (R58.6): the milestone would close before the work is due.
  for (const card of cards.filter((one) => one.due_after_milestone && !one.overdue && one.state !== 'blocked' && one.state !== 'done' && one.due_date)) {
    const milestone = card.milestone;
    const named = milestone ? ` ${milestone.name}${milestone.due_date ? ` (${dateWords(milestone.due_date)})` : ''}` : '';
    lines.push({item: card.title, rest: ` is due ${dateWords(card.due_date!)}, after its milestone${named}.`});
  }
  for (const column of board.columns.filter((one) => one.over_limit && one.limit)) lines.push({item: null, rest: `${column.label} holds ${column.count}, over its limit of ${column.limit}.`});
  return lines;
}

/** The save bar's sentence: "You changed the In progress limit from 3 to 4.", or each field changed when several. */
export function settingsChange(before: Readonly<Record<string, string>>, after: Readonly<Record<string, string>>, labels: Readonly<Record<string, string>>): string | null {
  const changed = Object.keys(after).filter((key) => (before[key] ?? '') !== (after[key] ?? ''));
  if (!changed.length) return null;
  if (changed.length === 1) {
    const key = changed[0];
    return `You changed ${labels[key] ?? key} from ${before[key] || 'none'} to ${after[key] || 'none'}.`;
  }
  return `You changed ${listOf(changed.map((key) => labels[key] ?? key))}.`;
}

/** Each live thing that keeps a project from archiving (D145), named: claims by holder, locks and runs. */
export function archiveBlockers(
  blocking: {readonly claims?: readonly string[]; readonly locks?: readonly string[]; readonly runs?: readonly string[]},
  claims: readonly Claim[],
  locks: ReadonlyMap<string, {readonly title: string; readonly holder: string | null}>,
  runs: ReadonlyMap<string, {readonly title: string; readonly step: string | null}>,
): string[] {
  const byHolder = new Map<string, string[]>();
  for (const id of blocking.claims ?? []) {
    const claim = claims.find((one) => one.id === id);
    const holder = claim?.holder.member?.display_name ?? 'Someone';
    const name = claim ? resourceName(claim) : id;
    byHolder.set(holder, [...(byHolder.get(holder) ?? []), name]);
  }
  const lines = [...byHolder].map(([holder, names]) => `${possessive(holder)} ${names.length === 1 ? 'claim' : 'claims'} on ${listOf(names)}`);
  for (const id of blocking.locks ?? []) {
    const lock = locks.get(id);
    lines.push(`The lock on ${lock?.title ?? id}${lock?.holder ? `, held by ${lock.holder}` : ''}`);
  }
  for (const id of blocking.runs ?? []) {
    const run = runs.get(id);
    lines.push(`The run of ${run?.title ?? id}${run?.step ? `, at ${run.step}` : ''}`);
  }
  return lines;
}

function resourceName(claim: Claim): string {
  const resource = claim.resource;
  if (resource.kind === 'doc_part') return resource.part?.path?.at(-1) ?? resource.part?.label ?? documentName(resource);
  if (resource.kind === 'dataset' && resource.dataset) return `${resource.dataset.namespace}.${resource.dataset.name}`;
  if (resource.kind === 'path') return (resource.patterns ?? []).join(', ');
  return resource.named ?? resource.item ?? documentName(resource);
}
