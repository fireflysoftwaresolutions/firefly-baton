import {count, listOf, possessive, type PolicyDocument, type PolicyDocumentPatch, type Session} from 'baton-ui';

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

export const FIELD_NAMES: Record<PolicyField, string> = {
  enforcement: 'Enforcement',
  kinds_needing_claims: 'What needs a claim',
  auto_claim: 'Automatic claims',
  auto_mode: 'Mode for automatic claims',
  lease_minutes: 'Lease time',
  max_hold_minutes: 'Maximum hold',
  wait_minutes: 'Wait in queue',
  lock_hours: 'Work item lock',
  handoff_window_hours: 'Handoff window',
  exempt_paths: 'Never claimed automatically',
  shared_paths: 'Shared by default',
  fail: 'When baton is unreachable',
  approvals: 'Approvals',
  path_case: 'Path case',
};

/** The number fields with their range and unit, from the contract's PolicyDocument (R8.1). */
export const NUMBER_FIELDS: Record<'lease_minutes' | 'max_hold_minutes' | 'wait_minutes' | 'lock_hours' | 'handoff_window_hours', {readonly min: number; readonly max: number; readonly unit: 'minutes' | 'hours'; readonly meaning: string}> = {
  lease_minutes: {min: 2, max: 60, unit: 'minutes', meaning: 'A claim lapses this long after the last heartbeat.'},
  max_hold_minutes: {min: 15, max: 4320, unit: 'minutes', meaning: 'Then waiters go first.'},
  wait_minutes: {min: 1, max: 480, unit: 'minutes', meaning: 'A request waits this long in the queue before it gives up.'},
  lock_hours: {min: 1, max: 72, unit: 'hours', meaning: 'A work item lock lapses this long after no session works on it.'},
  handoff_window_hours: {min: 1, max: 168, unit: 'hours', meaning: 'A handoff nobody accepts expires after this long.'},
};

const KIND_WORDS: Record<string, string> = {path: 'Paths', item: 'Work items', named: 'Named resources', doc: 'Documents', activity: 'Activities'};

/** A field's value in words, for change summaries: "advise", "10 minutes", "Paths, Work items". */
export function valueWords(field: PolicyField, document: PolicyDocument): string {
  switch (field) {
    case 'kinds_needing_claims':
      return document.kinds_needing_claims.length ? listOf(document.kinds_needing_claims.map((kind) => KIND_WORDS[kind] ?? kind)) : 'nothing';
    case 'auto_claim':
      return document.auto_claim ? 'on' : 'off';
    case 'exempt_paths':
    case 'shared_paths':
      return document[field].length ? document[field].join(', ') : 'none';
    case 'fail':
      return document.fail === 'open' ? 'keep working and warn' : 'pause edits';
    case 'approvals':
      return `${document.approvals.plan_approvers === 'maintainers' ? 'maintainers and admins' : 'any contributor'}${document.approvals.agent_approvals_for.length ? ', agents for them' : ''}`;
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
    default:
      return String(document[field]);
  }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** The fields whose value differs between two documents, in form order. */
export function changedFields(before: PolicyDocument, after: PolicyDocument): PolicyField[] {
  return POLICY_FIELDS.filter((field) => !same(before[field], after[field]));
}

/** "Enforcement: advise to enforce" */
export function changeLine(field: PolicyField, before: PolicyDocument, after: PolicyDocument): string {
  return `${FIELD_NAMES[field]}: ${valueWords(field, before)} to ${valueWords(field, after)}`;
}

/** "1 unsaved change. Enforcement: advise to enforce. Nothing changes for Payments until you save it with a reason." */
export function unsavedSummary(fields: readonly PolicyField[], before: PolicyDocument, after: PolicyDocument, project: string): string {
  const lines = fields.map((field) => changeLine(field, before, after)).join('; ');
  return `${count(fields.length, 'unsaved change')}. ${lines}. Nothing changes for ${project} until you save ${fields.length === 1 ? 'it' : 'them'} with a reason.`;
}

/** What a change means for the people of the project, for the review dialog. */
export function changeMeaning(field: PolicyField, after: PolicyDocument, project: string): string {
  switch (field) {
    case 'enforcement':
      return after.enforcement === 'enforce'
        ? `Agents in ${project} will be stopped, not warned, when they edit a path someone else holds.`
        : `Agents in ${project} will be warned, not stopped, when they edit a path someone else holds.`;
    case 'lease_minutes':
      return `A claim lapses ${count(after.lease_minutes, 'minute')} after its session’s last heartbeat.`;
    case 'max_hold_minutes':
      return `After ${count(after.max_hold_minutes, 'minute')} of holding, waiters go first.`;
    case 'fail':
      return after.fail === 'closed' ? `When baton is unreachable, agents pause edits that need a claim in ${project}.` : `When baton is unreachable, agents keep working and are warned.`;
    case 'path_case':
      return after.path_case === 'sensitive' ? 'Sessions on case-insensitive file systems may then miss a conflict.' : 'src/API/Users.py and src/api/users.py become one path.';
    case 'auto_claim':
      return after.auto_claim ? 'Agents claim what they edit on their own.' : 'Agents claim only what they ask for.';
    default:
      return `It applies to everyone working in ${project}.`;
  }
}

/** "This affects 4 people and 6 live sessions in Payments." from the live sessions of the project. */
export function reach(sessions: readonly Session[], project: string): string {
  const live = sessions.filter((session) => session.state !== 'ended');
  const people = new Set(live.map((session) => session.member?.id ?? session.on_behalf_of?.id ?? session.id));
  return `This affects ${count(people.size, 'person', 'people')} and ${count(live.length, 'live session')} in ${project}.`;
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

/** The project's answer: "Payments warns on conflicts (advise). Claims last 10 minutes and renew with heartbeats." */
export function policyAnswer(project: string, effective: PolicyDocument): string {
  const mode = effective.enforcement === 'advise' ? `${project} warns on conflicts (advise).` : `${project} stops edits on conflicts (enforce).`;
  return `${mode} Claims last ${count(effective.lease_minutes, 'minute')} and renew with heartbeats.`;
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
