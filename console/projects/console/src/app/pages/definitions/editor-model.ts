import {count, listOf, possessive, type ItemType} from 'baton-ui';
import {needsList} from '../../ui/add-item/add-item-model';

/** The two kinds of definition the console edits: a work item type's template and a playbook (D106: no form builder). */
export type DefinitionKind = 'item-type' | 'playbook';

/** One problem of the check, at its place in the text: the caret moves to `offset`. */
export interface EditorProblem {
  readonly offset: number;
  readonly line: number;
  readonly text: string;
}

/** The registry's size limit for a document (64 KiB), which the check says before publishing does. */
export const MAX_DOCUMENT_BYTES = 64 * 1024;

/** The parts baton fills in for the next version: the reader never edits them. */
const FILLED_IN = ['ref', 'version', 'built_in'];

/** The document as the editor shows it: the version it starts from, without what the next version fills in. */
export function editableText(document: Record<string, unknown>): string {
  const shown = Object.fromEntries(Object.entries(document).filter(([key]) => !FILLED_IN.includes(key)));
  return JSON.stringify(shown, null, 2);
}

/** The text as a document, or the problem that stops it from being one: its size, or the JSON mistake with its line. */
export function readDocument(text: string): {readonly document: Record<string, unknown>} | {readonly problem: EditorProblem} {
  const bytes = new TextEncoder().encode(text).length;
  if (bytes > MAX_DOCUMENT_BYTES) {
    return {problem: {offset: 0, line: 1, text: `The document is ${Math.max(65, Math.round(bytes / 1024))} KB; the most is ${MAX_DOCUMENT_BYTES / 1024} KB.`}};
  }
  try {
    const value: unknown = JSON.parse(text);
    if (value === null || typeof value !== 'object' || Array.isArray(value)) return {problem: {offset: 0, line: 1, text: 'Line 1: the document is one JSON object, in { and }.'}};
    return {document: value as Record<string, unknown>};
  } catch (error) {
    const offset = mistakeOffset(text, error instanceof Error ? error.message : '');
    return {problem: {offset, line: lineAt(text, offset), text: `Line ${lineAt(text, offset)}: this is not valid JSON here. Check the commas, quotes and brackets.`}};
  }
}

/** Where JSON.parse stopped: the position its message names, else the end of the text. */
function mistakeOffset(text: string, message: string): number {
  const position = /position (\d+)/.exec(message);
  if (position) return Math.min(Number(position[1]), text.length);
  const lineColumn = /line (\d+) column (\d+)/.exec(message);
  if (lineColumn) {
    const lines = text.split('\n').slice(0, Number(lineColumn[1]) - 1);
    return lines.reduce((sum, line) => sum + line.length + 1, 0) + Number(lineColumn[2]) - 1;
  }
  return text.length;
}

export function lineAt(text: string, offset: number): number {
  let line = 1;
  for (let at = 0; at < offset && at < text.length; at++) if (text[at] === '\n') line++;
  return line;
}

/**
 * The check's problems in words, each at its line and place: "Line 14, fields › 2 › value_kind: use one of …". A
 * problem of an object that a more precise problem inside it explains is left out, so the reader fixes one thing.
 */
export function checkProblems(text: string, errors: readonly {readonly pointer: string; readonly message: string}[]): EditorProblem[] {
  const kept = errors.filter((error) => !errors.some((other) => other !== error && other.pointer.startsWith(`${error.pointer}/`)));
  const offsets = valueOffsets(text);
  return kept.map((error) => placed(text, offsets, error.pointer, problemWords(error.message))).sort((a, b) => a.offset - b.offset);
}

/** One problem at the place `pointer` names in the text, in the words given. */
function placed(text: string, offsets: Map<string, number>, pointer: string, words: string): EditorProblem {
  const offset = offsetOf(offsets, pointer);
  const line = lineAt(text, offset);
  const place = placeWords(pointer);
  return {offset, line, text: `Line ${line}${place ? `, ${place}` : ''}: ${words}`};
}

/** A check the type's template requires that no step asks for, as publishSchemaVersion's 422 names it in fields. */
interface RequiredCheck {
  readonly item_type: string;
  readonly kind: string;
  readonly on: string;
}

/** One error of a refused publication; a dropped check carries its fields, which place it whatever its words. */
interface RefusedError {
  readonly pointer: string;
  readonly message: string;
  readonly required_check?: RequiredCheck;
}

/**
 * The problems of a document baton refused to publish (422 validation), each error under /document at its line and
 * place, as the check names its own. A check the type's template requires that no step asks for any more is placed at
 * the checks of the step that asked for it in the version the editor starts from, and named with that step: "Line 28,
 * steps › 2 › checks: Developmental review no longer asks for the peer review of the document version that the
 * document type requires. A playbook can add requirements, never remove them."
 */
export function refusedProblems(text: string, before: Record<string, unknown>, errors: readonly RefusedError[]): EditorProblem[] {
  const inside = errors.filter((error) => error.pointer === '/document' || error.pointer.startsWith('/document/')).map((error) => ({...error, pointer: error.pointer.slice('/document'.length)}));
  const offsets = valueOffsets(text);
  const read = readDocument(text);
  const steps = 'document' in read ? array<Step>(read.document['steps']) : [];
  const idWords = (id: string) => id.replace(/_/g, ' ');
  const dropped = inside.flatMap((error) => {
    if (!error.required_check) return [];
    const {item_type: type, kind, on} = error.required_check;
    const asks = (step: Step) => array<{readonly kind?: string; readonly on?: string}>(step['checks']).some((check) => check.kind === kind && check.on === on);
    const at = steps.findIndex((step) => !asks(step) && array<Step>(before['steps']).some((was) => was.key === step.key && asks(was)));
    const need = `the ${idWords(kind)} of the ${idWords(on)} that the ${type} type requires. A playbook can add requirements, never remove them.`;
    return [at < 0 ? placed(text, offsets, error.pointer, `No step asks for ${need}`) : placed(text, offsets, `/steps/${at}/checks`, `${steps[at].name ?? steps[at].key} no longer asks for ${need}`)];
  });
  const others = checkProblems(text, inside.filter((error) => !error.required_check));
  return [...others, ...dropped].sort((a, b) => a.offset - b.offset);
}

interface CheckNeed {readonly kind?: string; readonly on?: string | null; readonly min?: number}

/**
 * The checks a playbook's type template requires on a result kind that no step asks for at the template's minimum,
 * as publishSchemaVersion refuses them (422, one error at /document/steps each): the check names them as the reader
 * types, and refusedProblems words and places them either way. A check on no result kind joins the steps that end
 * the work at run time, so no step needs to name it.
 */
export function droppedChecks(playbook: Record<string, unknown>, required: readonly CheckNeed[]): RefusedError[] {
  const asked = array<Step>(playbook['steps']).flatMap((step) => array<CheckNeed>(step['checks']));
  const type = String(playbook['item_type']);
  return required
    .filter((need) => !!need.on && !asked.some((one) => one.kind === need.kind && one.on === need.on && (one.min ?? 1) >= (need.min ?? 1)))
    .map((need) => ({
      pointer: '/document/steps',
      message: `the ${type} template requires a ${need.kind} check on ${need.on}: no step asks for it`,
      required_check: {item_type: type, kind: String(need.kind), on: String(need.on)},
    }));
}

/** "/fields/1/value_kind" → "fields › 2 › value_kind": places count from 1, as people do. */
function placeWords(pointer: string): string {
  return pointer
    .split('/')
    .slice(1)
    .map((part) => part.replace(/~1/g, '/').replace(/~0/g, '~'))
    .map((part) => (/^\d+$/.test(part) ? String(Number(part) + 1) : part))
    .join(' › ');
}

/** A validator's message in words that say how to fix it; one it has no words for, as it came. */
function problemWords(message: string): string {
  if (message === 'required') return 'add it; it is required.';
  const allowed = /is not one of \[(.*)\]$/.exec(message);
  if (allowed) {
    const names = allowed[1].split(',').map((one) => one.trim().replace(/^'|'$/g, ''));
    return `use one of ${names.length > 1 ? `${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}` : names[0]}.`;
  }
  const type = /is not of type '(\w+)'/.exec(message);
  if (type) return `use ${TYPE_WORDS[type[1]] ?? type[1]}.`;
  const extra = /Additional properties are not allowed \((.+) (?:was|were) unexpected\)/.exec(message);
  if (extra) return `${extra[1].replace(/'/g, '')} is not part of this kind of document; remove it.`;
  if (/is too long|has too many items|is longer than/.test(message)) return 'it is too long.';
  if (/is too short|should be non-empty|has too few items/.test(message)) return 'it is too short or empty.';
  if (/does not match/.test(message)) return 'it does not have the form this place needs.';
  if (/should not be valid under|is not allowed for/.test(message)) return 'this combination is not allowed here.';
  return message.endsWith('.') ? message : `${message}.`;
}

const TYPE_WORDS: Record<string, string> = {
  string: 'text in quotes',
  integer: 'a whole number',
  number: 'a number',
  boolean: 'true or false',
  array: 'a list in [ and ]',
  object: 'an object in { and }',
};

/** Where each value of a valid JSON text starts, by its JSON pointer; the root at "". */
function valueOffsets(text: string): Map<string, number> {
  const offsets = new Map<string, number>();
  let at = 0;
  const space = () => {
    while (at < text.length && /\s/.test(text[at])) at++;
  };
  const string = () => {
    const start = at++;
    while (at < text.length && text[at] !== '"') at += text[at] === '\\' ? 2 : 1;
    at++;
    return JSON.parse(text.slice(start, at)) as string;
  };
  const value = (pointer: string): void => {
    space();
    offsets.set(pointer, at);
    const char = text[at];
    if (char === '{') {
      at++;
      space();
      while (at < text.length && text[at] !== '}') {
        space();
        const key = string();
        space();
        at++; // the colon
        value(`${pointer}/${key.replace(/~/g, '~0').replace(/\//g, '~1')}`);
        space();
        if (text[at] === ',') at++;
        space();
      }
      at++;
    } else if (char === '[') {
      at++;
      space();
      let index = 0;
      while (at < text.length && text[at] !== ']') {
        value(`${pointer}/${index++}`);
        space();
        if (text[at] === ',') at++;
        space();
      }
      at++;
    } else if (char === '"') {
      string();
    } else {
      while (at < text.length && !/[\s,\]}]/.test(text[at])) at++;
    }
  };
  try {
    value('');
  } catch {
    // Not valid JSON: the places found so far stay.
  }
  return offsets;
}

/** The offset of the value at `pointer`, or of the nearest object or list that holds where it would be. */
function offsetOf(offsets: Map<string, number>, pointer: string): number {
  for (let parts = pointer.split('/'); parts.length; parts = parts.slice(0, -1)) {
    const found = offsets.get(parts.join('/'));
    if (found !== undefined) return found;
  }
  return 0;
}

/** RFC 8785-like canonical text, enough to tell whether two documents differ in anything but the order of keys. */
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value && typeof value === 'object') {
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonical((value as Record<string, unknown>)[key])}`)
      .join(',')}}`;
  }
  return JSON.stringify(value);
}

interface Named {readonly name: string; readonly label?: string; readonly value_kind?: string; readonly required?: boolean; readonly choices?: readonly unknown[]}
interface Step {readonly key: string; readonly name?: string; readonly performer?: {readonly role?: string; readonly capability?: string}; readonly [key: string]: unknown}

const array = <T>(value: unknown): T[] => (Array.isArray(value) ? (value as T[]) : []);

const VALUE_WORDS: Record<string, string> = {text: 'text', long_text: 'long text', number: 'number', date: 'date', member: 'member', uri: 'link', boolean: 'yes or no'};

function fieldWords(field: Named): string {
  const kind = field.value_kind === 'choice' ? `choice of ${field.choices?.length ?? 0}` : (VALUE_WORDS[field.value_kind ?? ''] ?? field.value_kind ?? 'value');
  return `${kind}, ${field.required ? 'required' : 'optional'}`;
}

/** Fields or sections added, removed, renamed (a removed and an added one with the same label and kind), made required or optional. */
function namedChanges(what: 'field' | 'section', before: readonly Named[], after: readonly Named[]): string[] {
  const changes: string[] = [];
  const renamed = new Set<string>();
  for (const old of before) {
    if (after.some((one) => one.name === old.name)) continue;
    const match = after.find((one) => !before.some((other) => other.name === one.name) && !renamed.has(one.name) && one.label === old.label && one.value_kind === old.value_kind);
    if (match) {
      renamed.add(match.name);
      changes.push(`Renames the ${what} ${old.label ?? old.name} from ${old.name} to ${match.name}.`);
    } else {
      changes.push(`Removes the ${what} ${old.label ?? old.name}.`);
    }
  }
  for (const added of after) {
    if (before.some((one) => one.name === added.name) || renamed.has(added.name)) continue;
    changes.push(`Adds the ${what} ${added.label ?? added.name} (${what === 'field' ? fieldWords(added) : added.required ? 'required' : 'optional'}).`);
  }
  for (const now of after) {
    const old = before.find((one) => one.name === now.name);
    if (!old) continue;
    if (old.label !== now.label) changes.push(`Relabels the ${what} ${old.label ?? old.name} as ${now.label ?? now.name}.`);
    if (!!old.required !== !!now.required) changes.push(`Makes the ${what} ${now.label ?? now.name} ${now.required ? 'required' : 'optional'}.`);
    if (old.value_kind !== now.value_kind || canonical(old.choices ?? null) !== canonical(now.choices ?? null)) changes.push(`Changes the values the ${what} ${now.label ?? now.name} takes to ${fieldWords(now).split(',')[0]}.`);
  }
  return changes;
}

function listChanges(before: readonly string[], after: readonly string[], added: (one: string) => string, removed: (one: string) => string): string[] {
  return [...before.filter((one) => !after.includes(one)).map(removed), ...after.filter((one) => !before.includes(one)).map(added)];
}

function templateChanges(before: Record<string, unknown>, after: Record<string, unknown>): string[] {
  const needs = (document: Record<string, unknown>) =>
    needsList({required_checks: array(document['required_checks']), required_approvals: array(document['required_approvals'])} as Pick<ItemType, 'required_checks' | 'required_approvals'>);
  const changes = [
    ...(before['title'] !== after['title'] ? [`Renames the template ${String(before['title'] ?? '')} to ${String(after['title'] ?? '')}.`] : []),
    ...(before['description'] !== after['description'] ? ['Changes the description.'] : []),
    ...namedChanges('field', array<Named>(before['fields']), array<Named>(after['fields'])),
    ...namedChanges('section', array<Named>(before['sections']), array<Named>(after['sections'])),
    ...listChanges(array<string>(before['done_when']), array<string>(after['done_when']), (one) => `Adds the done-when criterion “${one}”.`, (one) => `Removes the done-when criterion “${one}”.`),
    ...listChanges(needs(before), needs(after), (one) => `Done also needs ${one}.`, (one) => `Done no longer needs ${one}.`),
    ...listChanges(array<string>(before['result_kinds']), array<string>(after['result_kinds']), (one) => `Adds the result kind ${one}.`, (one) => `Removes the result kind ${one}.`),
    ...(before['procedure'] !== after['procedure'] ? [`Changes the procedure to ${String(after['procedure'] ?? 'one step')}.`] : []),
  ];
  return changes;
}

function performerWords(performer: Step['performer']): string {
  if (performer?.role) return performer.role === 'requester' ? 'the requester' : `a ${performer.role}`;
  if (performer?.capability) return `whoever has the ${performer.capability} capability`;
  return 'anyone';
}

/** The steps kept in place: the longest run of shared steps already in order; the others moved. */
function stepsKept(before: readonly Step[], after: readonly Step[]): Set<string> {
  const shared = after.filter((step) => before.some((one) => one.key === step.key));
  const ranks = shared.map((step) => before.findIndex((one) => one.key === step.key));
  const tails: number[] = [];
  const previous: number[] = [];
  for (let at = 0; at < ranks.length; at++) {
    let low = 0;
    let high = tails.length;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (ranks[tails[middle]] < ranks[at]) low = middle + 1;
      else high = middle;
    }
    previous[at] = low > 0 ? tails[low - 1] : -1;
    tails[low] = at;
  }
  const kept = new Set<string>();
  for (let at = tails.length ? tails[tails.length - 1] : -1; at >= 0; at = previous[at]) kept.add(shared[at].key);
  return kept;
}

function playbookChanges(before: Record<string, unknown>, after: Record<string, unknown>): string[] {
  const old = array<Step>(before['steps']);
  const now = array<Step>(after['steps']);
  const name = (step: Step) => step.name ?? step.key;
  const kept = stepsKept(old, now);
  const changes = [
    ...(before['title'] !== after['title'] ? [`Renames the playbook ${String(before['title'] ?? '')} to ${String(after['title'] ?? '')}.`] : []),
    ...(before['description'] !== after['description'] ? ['Changes the description.'] : []),
    ...(canonical(before['inputs'] ?? null) !== canonical(after['inputs'] ?? null) ? ['Changes what the playbook asks for when it starts.'] : []),
    ...now.filter((step) => !old.some((one) => one.key === step.key)).map((step) => `Adds the step ${name(step)}.`),
    ...old.filter((step) => !now.some((one) => one.key === step.key)).map((step) => `Removes the step ${name(step)}.`),
    ...now.flatMap((step, at) => (old.some((one) => one.key === step.key) && !kept.has(step.key) ? [`Moves the step ${name(step)} to place ${at + 1}.`] : [])),
  ];
  for (const step of now) {
    const was = old.find((one) => one.key === step.key);
    if (!was) continue;
    if (canonical(was.performer ?? null) !== canonical(step.performer ?? null)) changes.push(`${name(step)} is now done by ${performerWords(step.performer)}.`);
    const needs = (one: Step) => canonical(['entry_criteria', 'exit_criteria', 'results', 'checks', 'approvals', 'optional', 'for_each'].map((key) => one[key] ?? null));
    if (needs(was) !== needs(step)) changes.push(`Changes what the step ${name(step)} needs.`);
    if (canonical(was['transitions'] ?? null) !== canonical(step['transitions'] ?? null) || canonical(was['outcomes'] ?? null) !== canonical(step['outcomes'] ?? null)) changes.push(`Changes where the step ${name(step)} leads.`);
  }
  return changes;
}

/** What changes from the version it starts from, in words; empty when the document is the same. */
export function changesOf(kind: DefinitionKind, before: Record<string, unknown>, after: Record<string, unknown>): string[] {
  const strip = (document: Record<string, unknown>) => Object.fromEntries(Object.entries(document).filter(([key]) => !FILLED_IN.includes(key)));
  if (canonical(strip(before)) === canonical(strip(after))) return [];
  const changes = kind === 'item-type' ? templateChanges(before, after) : playbookChanges(before, after);
  return changes.length ? changes : ['Changes other parts of the document.'];
}

/** The key a type's name gives: lowercase letters, digits and hyphens, starting with a letter. */
export function keyFrom(name: string): string {
  return name
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^[^a-z]+/, '')
    .replace(/-+$/, '')
    .slice(0, 40)
    .replace(/-+$/, '');
}

/** The prefixes baton keeps for its own ids (createItemType answers 409 item-type-taken for them). */
const RESERVED: Record<string, string> = {
  P: 'plans',
  L: 'lessons',
  D: 'decisions',
  E: 'events',
  M: 'messages',
  R: 'requirements',
  AC: 'acceptance criteria',
  EC: 'edge cases',
  UC: 'use cases',
  OQ: 'open questions',
  NFR: 'non-functional requirements',
  PO: 'product decisions',
};

/** The prefix, checked as it is typed: free, another type's, reserved, or not 1 to 3 capital letters. */
export function prefixCheck(prefix: string, types: readonly Pick<ItemType, 'name' | 'prefix'>[]): {readonly ok: boolean; readonly text: string} {
  if (!prefix) return {ok: false, text: 'Pick 1 to 3 capital letters, such as MB.'};
  if (!/^[A-Z]{1,3}$/.test(prefix)) return {ok: false, text: 'Use 1 to 3 capital letters, such as MB.'};
  const reserved = RESERVED[prefix];
  if (reserved) return {ok: false, text: `${prefix} is reserved for ${reserved}; pick another.`};
  const taken = types.find((type) => type.prefix === prefix);
  if (taken) return {ok: false, text: `${prefix} is already ${possessive(taken.name)} prefix.`};
  return {ok: true, text: `${prefix} is free.`};
}

/** Who it affects, for a template: the items of the type that stay on the version it starts from. */
export function itemsStay(total: number | null, typeName: string, version: number, organization: string): string {
  const kind = typeName.toLowerCase();
  if (total === null) return `${typeName} items keep the version they were created with until someone moves them with a reason.`;
  if (total === 0) return `No ${kind} item uses version ${version} yet.`;
  return total === 1
    ? `The 1 ${kind} item in ${organization} stays on version ${version} until someone moves it with a reason.`
    : `The ${total.toLocaleString('en-US')} ${kind} items in ${organization} stay on version ${version} until someone moves them with a reason.`;
}

/** Who it affects, for a playbook: the running and blocked runs that stay on the version they started with. */
export function runsStay(total: number | null, version: number): string {
  if (total === null) return 'Running runs stay on the version they started with.';
  if (total === 0) return `No run follows version ${version}.`;
  return total === 1 ? `1 run follows version ${version} and stays on it.` : `${count(total, 'run')} follow version ${version} and stay on it.`;
}

/** The withdraw dialog's items line: up to three items written under the version, then how many more. */
export function withdrawItems(ids: readonly string[], total: number | null, version: number): string {
  if (total === null) return `Items written under version ${version} stay valid and readable under it.`;
  if (total === 0 || !ids.length) return `No item was written under version ${version}.`;
  const shown = ids.slice(0, 3);
  const more = total - shown.length;
  const names = more > 0 ? `${shown.join(', ')} and ${more} more` : listOf(shown);
  return `${names}, written under version ${version}, ${total === 1 ? 'stays' : 'stay'} valid and readable under it.`;
}

/** The withdraw dialog's runs line for a playbook: the runs that keep running on the version, and where new ones start. */
export function withdrawRuns(total: number | null, version: number, fixed: number): string {
  const next = `New runs start on version ${fixed}.`;
  if (total === null) return `Runs that follow version ${version} keep running on it. ${next}`;
  if (total === 0) return `No run follows version ${version}. ${next}`;
  return `${count(total, 'run')} ${total === 1 ? 'follows' : 'follow'} version ${version} and ${total === 1 ? 'keeps' : 'keep'} running on it. ${next}`;
}

