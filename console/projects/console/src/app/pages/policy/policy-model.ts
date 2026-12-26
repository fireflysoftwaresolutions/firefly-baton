import {absoluteTime, count, firstName, listOf, possessive, type Policy, type PolicyDocument, type PolicyDocumentPatch, type Session} from 'baton-ui';

/** The policy fields the console edits, in the order of the form. */
export type PolicyField =
  | 'enforcement'
  | 'kinds_needing_claims'
  | 'auto_claim'
  | 'auto_mode'
  | 'lease_minutes'
  | 'max_hold_minutes'
  | 'wait_minutes'
  | 'lock_hours'
  | 'handoff_window_hours'
  | 'exempt_paths'
  | 'shared_paths'
  | 'fail'
  | 'approvals'
  | 'path_case';

export const POLICY_FIELDS: readonly PolicyField[] = [
  'enforcement',
  'kinds_needing_claims',
  'auto_claim',
  'auto_mode',
  'lease_minutes',
  'max_hold_minutes',
  'wait_minutes',
  'lock_hours',
  'handoff_window_hours',
  'exempt_paths',
  'shared_paths',
  'fail',
  'approvals',
  'path_case',
];

/** Each field's name as the form labels it; change lines and summaries use it with a lower-case first letter. */
export const FIELD_NAMES: Record<PolicyField, string> = {
  enforcement: 'When two agents want the same part',
  kinds_needing_claims: 'What agents claim',
  auto_claim: 'Automatic claims',
  auto_mode: 'An automatic claim',
  lease_minutes: 'A claim after its session’s last sign of life',
  max_hold_minutes: 'The longest anyone holds a part',
  wait_minutes: 'Waiting in line',
  lock_hours: 'A work item’s lock with no work on it',
  handoff_window_hours: 'An unanswered handoff',
  exempt_paths: 'Never claimed automatically',
  shared_paths: 'Shared by default',
  fail: 'When baton cannot be reached',
  approvals: 'Who approves results',
  path_case: 'Letter case in paths',
};

/** The number fields with their range, unit and the help under the field, from the contract's PolicyDocument (R8.1). */
export const NUMBER_FIELDS: Record<'lease_minutes' | 'max_hold_minutes' | 'wait_minutes' | 'lock_hours' | 'handoff_window_hours', {readonly min: number; readonly max: number; readonly unit: 'minutes' | 'hours'; readonly after?: string}> = {
  lease_minutes: {min: 2, max: 60, unit: 'minutes'},
  max_hold_minutes: {min: 15, max: 4320, unit: 'minutes', after: '; then whoever waits goes first'},
  wait_minutes: {min: 1, max: 480, unit: 'minutes'},
  handoff_window_hours: {min: 1, max: 168, unit: 'hours'},
  lock_hours: {min: 1, max: 72, unit: 'hours', after: '. Any work of its holder renews it; they are told an hour before it ends.'},
};

/** "Minutes, 2 to 60", "Minutes, 15 to 4,320; then whoever waits goes first": the help under a number field. */
export function numberHint(field: keyof typeof NUMBER_FIELDS): string {
  const range = NUMBER_FIELDS[field];
  const unit = range.unit === 'minutes' ? 'Minutes' : 'Hours';
  return `${unit}, ${range.min.toLocaleString('en-US')} to ${range.max.toLocaleString('en-US')}${range.after ?? ''}`;
}

/** "Use 2 to 60 minutes." for a number out of its range or not whole; null when it fits. */
export function numberProblem(field: keyof typeof NUMBER_FIELDS, value: number): string | null {
  const range = NUMBER_FIELDS[field];
  if (Number.isInteger(value) && value >= range.min && value <= range.max) return null;
  return `Use ${range.min.toLocaleString('en-US')} to ${range.max.toLocaleString('en-US')} ${range.unit}.`;
}

/** The kinds of parts agents claim, non-code first, as the form names them. */
export const KIND_WORDS: Record<PolicyDocument['kinds_needing_claims'][number], string> = {
  doc_part: 'Sections of documents, when an agent edits them',
  doc: 'Whole documents, when an agent edits one',
  dataset: 'Tables and partitions of datasets, when an agent writes them',
  named: 'Questions and topics of a research corpus',
  item: 'Work items, when an agent works on one',
  activity: 'Activities an agent runs',
  path: 'Paths of a repository, when a coding agent edits them',
};

const KIND_SHORT: Record<string, string> = {doc_part: 'sections', doc: 'documents', dataset: 'datasets', named: 'questions and topics', item: 'work items', activity: 'activities', path: 'paths'};

/** A field's value in words, for change lines: "Warn", "10 minutes", "sections and paths". */
export function valueWords(field: PolicyField, document: PolicyDocument): string {
  switch (field) {
    case 'enforcement':
      return document.enforcement === 'enforce' ? 'Stop' : 'Warn';
    case 'kinds_needing_claims':
      return document.kinds_needing_claims.length ? listOf(document.kinds_needing_claims.map((kind) => KIND_SHORT[kind] ?? kind)) : 'nothing';
    case 'auto_claim':
      return document.auto_claim ? 'on' : 'off';
    case 'auto_mode':
      return {exclusive: 'Exclusive', shared: 'Shared', intent: 'Intent'}[document.auto_mode];
    case 'exempt_paths':
    case 'shared_paths':
      return document[field].length ? document[field].join(', ') : 'none';
    case 'fail':
      return document.fail === 'open' ? 'Keep working and warn' : 'Pause edits that need a claim';
    case 'approvals':
      return `${document.approvals.plan_approvers === 'maintainers' ? 'Maintainers and admins' : 'Any contributor'}${document.approvals.agent_approvals_for.length ? ', agents for them' : ''}`;
    case 'path_case':
      return document.path_case === 'insensitive' ? 'case does not matter' : 'case matters';
    case 'lease_minutes':
    case 'max_hold_minutes':
    case 'wait_minutes':
    case 'lock_hours':
    case 'handoff_window_hours': {
      const value = document[field];
      return count(value, NUMBER_FIELDS[field].unit.slice(0, -1));
    }
  }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const lower = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);

/** The fields whose value differs between two documents, in form order. */
export function changedFields(before: PolicyDocument, after: PolicyDocument): PolicyField[] {
  return POLICY_FIELDS.filter((field) => !same(before[field], after[field]));
}

/** "when two agents want the same part, Warn to Stop" */
export function changeLine(field: PolicyField, before: PolicyDocument, after: PolicyDocument): string {
  return `${lower(FIELD_NAMES[field])}, ${valueWords(field, before)} to ${valueWords(field, after)}`;
}

/** The save bar: "1 change not saved: when two agents want the same part, Warn to Stop." */
export function unsavedSummary(fields: readonly PolicyField[], before: PolicyDocument, after: PolicyDocument): string {
  return `${count(fields.length, 'change')} not saved: ${fields.map((field) => changeLine(field, before, after)).join('; ')}.`;
}

/** Under a changed field: "Not saved: you changed this from Warn to Stop". */
export function unsavedField(field: PolicyField, before: PolicyDocument, after: PolicyDocument): string {
  return `Not saved: you changed this from ${valueWords(field, before)} to ${valueWords(field, after)}`;
}

/** What someone else saved meanwhile: "Raj changed waiting in line from 30 minutes to 20 minutes." */
export function conflictLine(by: string, field: PolicyField, before: PolicyDocument, after: PolicyDocument): string {
  return `${firstName(by)} changed ${lower(FIELD_NAMES[field])} from ${valueWords(field, before)} to ${valueWords(field, after)}.`;
}

/** What a change means for the people of the project, for the review dialog; one line or more. */
export function changeMeaning(field: PolicyField, after: PolicyDocument, project: string): string[] {
  switch (field) {
    case 'enforcement':
      return after.enforcement === 'enforce'
        ? [`Coding agents in ${project} are stopped, not warned, when they edit a path someone holds.`, 'Claims on documents, data and questions stay advisory: an edit in Word or Excel is never stopped.']
        : [`Agents in ${project} are warned, not stopped, when they work on a part someone holds.`];
    case 'lease_minutes':
      return [`A claim lapses ${count(after.lease_minutes, 'minute')} after its session’s last sign of life.`];
    case 'max_hold_minutes':
      return [`After ${count(after.max_hold_minutes, 'minute')} of holding a part, whoever waits goes first.`];
    case 'wait_minutes':
      return [`A request waits in line for ${count(after.wait_minutes, 'minute')} before it gives up.`];
    case 'fail':
      return [after.fail === 'closed' ? `When baton cannot be reached, agents in ${project} pause edits that need a claim.` : 'When baton cannot be reached, agents keep working and are warned.'];
    case 'path_case':
      return [after.path_case === 'sensitive' ? 'Sessions on case-insensitive file systems may then miss a conflict.' : 'src/API/Users.py and src/api/users.py become one path.'];
    case 'auto_claim':
      return [after.auto_claim ? 'Agents claim what they work on, on their own.' : 'Agents claim only what they ask for.'];
    default:
      return [`It applies to everyone working in ${project}.`];
  }
}

/** "It affects 4 people and 5 live agent sessions." from the live sessions of the project. */
export function reach(sessions: readonly Session[]): string {
  const live = sessions.filter((session) => session.state !== 'ended');
  const people = new Set(live.map((session) => session.member?.id ?? session.on_behalf_of?.id ?? session.id));
  return `It affects ${count(people.size, 'person', 'people')} and ${count(live.length, 'live agent session')}.`;
}

/** The sessions an enforcement change does not change, in words (cloud sessions without a runner identity, chats). */
export function unchangedSessions(sessions: readonly Session[], fields: readonly PolicyField[]): string[] {
  if (!fields.includes('enforcement')) return [];
  const live = sessions.filter((session) => session.state !== 'ended');
  const lines: string[] = [];
  for (const session of live.filter((one) => one.enforcement_cap === 'advise')) {
    const name = session.member?.display_name ?? 'A';
    lines.push(`${possessive(name)} cloud session has no runner identity, so it still only warns.`);
  }
  if (live.some((session) => session.device.kind === 'connector')) lines.push('Chat sessions edit no files.');
  return lines;
}

/** The page's context: "Version 6 by Lea Park, Dec 18: “Shorter wait for the launch week”". */
export function versionContext(policy: Pick<Policy, 'version' | 'created_at'> & {readonly created_by?: {readonly member?: {readonly display_name: string} | null} | null; readonly reason?: {readonly text: string} | null}, now: Date, zone: string): string {
  const at = new Date(policy.created_at);
  const day = absoluteTime(at, now, zone).replace(/, \d\d:\d\d$/, '');
  const when = /^\d\d:\d\d$/.test(day) ? 'today' : day;
  const by = policy.created_by?.member?.display_name;
  const reason = policy.reason?.text.trim();
  return `Version ${policy.version}${by ? ` by ${by}` : ''}, ${when}${reason ? `: “${reason}”` : ''}`;
}

/** "These apply only to acme/fee-engine, the project’s one repository." from the project's repository sources. */
export function repositoriesLine(repositories: readonly string[], project: string): string {
  if (!repositories.length) return `${project} has no repository, so these apply to none of its sources yet.`;
  if (repositories.length === 1) return `These apply only to ${repositories[0]}, the project’s one repository.`;
  return `These apply only to the project’s ${repositories.length} repositories: ${listOf(repositories)}.`;
}

/** Claim patterns the policy accepts: literal names, * inside a name, ** across folders (contracts/claims.md). */
export function patternProblem(pattern: string): string | null {
  const value = pattern.trim();
  if (!value) return 'Write a path or a pattern.';
  const rule = 'Use literal names, * inside a name or ** across folders. ? [ ] { } and \\ are not allowed.';
  if (/[?[\]{}\\]/.test(value) || value.startsWith('/')) return rule;
  const segments = value.replace(/\/$/, '').split('/');
  if (segments.some((segment) => !segment || segment === '.' || segment === '..' || (segment.includes('**') && segment !== '**'))) return rule;
  return null;
}

/** The document to store: the fields set for the project; every other field inherits the organization default. */
export function overridesOf(form: PolicyDocument, overridden: ReadonlySet<PolicyField>): PolicyDocumentPatch {
  const document: Partial<Record<PolicyField, unknown>> = {};
  for (const field of POLICY_FIELDS) if (overridden.has(field)) document[field] = form[field];
  return document as PolicyDocumentPatch;
}
