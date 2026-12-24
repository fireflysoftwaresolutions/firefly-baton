import {capitalize, count, listOf, possessive, type IconName, type ItemType, type PlaybookSummary, type SchemaVersion} from 'baton-ui';
import {KIND_ORDER, needsList, type TemplateWords} from '../../ui/add-item/add-item-model';

/** The kinds of work by their key, with an icon: the non-code ones first in the registry's own order. */
const TYPE_ICONS: Record<string, IconName> = {
  analysis: 'chart-column',
  bug: 'circle-alert',
  data: 'database',
  decision: 'circle-question-mark',
  deliverable: 'package',
  document: 'file-type',
  feature: 'rocket',
  research: 'text-quote',
  review: 'scan-eye',
  spike: 'lightbulb',
  task: 'list-checks',
};

export function typeIcon(type: Pick<ItemType, 'key'>): IconName {
  return TYPE_ICONS[type.key] ?? 'layers';
}

/** "12 kinds of work: 11 built in and 1 of Acme’s", or "Acme uses the 11 built-in kinds of work". */
export function typesContext(types: readonly ItemType[], organization: string): string {
  const own = types.filter((type) => !type.built_in).length;
  const builtIn = types.length - own;
  if (!own) return `${organization} uses the ${builtIn} built-in ${builtIn === 1 ? 'kind' : 'kinds'} of work`;
  return `${count(types.length, 'kind')} of work: ${builtIn} built in and ${own} of ${possessive(organization)}`;
}

/** "7 playbooks: 6 built in and 1 of Acme’s". */
export function playbooksContext(playbooks: readonly PlaybookSummary[], organization: string): string {
  const own = playbooks.filter((one) => one.namespace === 'org').length;
  const builtIn = playbooks.length - own;
  if (!own) return `${organization} uses the ${builtIn} built-in ${builtIn === 1 ? 'playbook' : 'playbooks'}`;
  return `${count(playbooks.length, 'playbook')}: ${builtIn} built in and ${own} of ${possessive(organization)}`;
}

/**
 * The playbook list's order (a non-code example first): the organization's own, then the built-in ones by the kind
 * of work they serve in the Add work item dialog's order (Research, Document, … Analysis, Data, then software), then
 * those for any work; within each, one that needs code comes after the others, then by title.
 */
export function playbooksInOrder(playbooks: readonly PlaybookSummary[]): PlaybookSummary[] {
  const rank = (one: PlaybookSummary) => {
    if (one.namespace === 'org') return -1;
    if (!one.item_type) return KIND_ORDER.length + 1;
    const at = KIND_ORDER.indexOf(one.item_type);
    return at < 0 ? KIND_ORDER.length : at;
  };
  const code = (one: PlaybookSummary) => (one.capabilities?.includes('code') ? 1 : 0);
  return [...playbooks].sort((a, b) => rank(a) - rank(b) || code(a) - code(b) || a.title.localeCompare(b.title));
}

/**
 * The Types list's order, as the playbooks' (a non-code example first): the organization's own kinds of work, then the
 * built-in ones in the Add work item dialog's order (Research, Document, … Analysis, Data, Task, then software), then
 * any other built-in kind by name. The registry answers in key order, which would put Bug second.
 */
export function typesInOrder(types: readonly ItemType[]): ItemType[] {
  const rank = (one: ItemType) => {
    if (!one.built_in) return -1;
    const at = KIND_ORDER.indexOf(one.key);
    return at < 0 ? KIND_ORDER.length : at;
  };
  return [...types].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
}

/** What done needs for a type, as one phrase: "A fact check of each finding"; its criteria when it asks for nothing. */
export function doneNeeds(type: Pick<ItemType, 'required_checks' | 'required_approvals'>): string {
  const needs = needsList(type);
  return needs.length ? capitalize(listOf(needs)) : 'Its done-when criteria';
}

/** "Built in", "Acme, version 3", "Built in, hidden". */
export function fromWords(type: Pick<ItemType, 'built_in' | 'version' | 'hidden'>, organization: string): string {
  const from = type.built_in ? 'Built in' : `${organization}, version ${type.version}`;
  return type.hidden ? `${from}, hidden` : from;
}

/** A registry reference's parts: "org:playbook/vendor-due-diligence@2". */
export function refParts(ref: string): {namespace: 'baton' | 'org'; kind: string; name: string; version: number} | null {
  const found = /^(baton|org):([a-z-]+)\/([a-z][a-z0-9_-]*)@(\d+)$/.exec(ref);
  return found ? {namespace: found[1] as 'baton' | 'org', kind: found[2], name: found[3], version: Number(found[4])} : null;
}

const VALUE_KINDS: Record<string, string> = {
  text: 'a text',
  long_text: 'a text',
  number: 'a number',
  date: 'a date',
  choice: 'a choice',
  member: 'a person',
  uri: 'a link',
  boolean: 'yes or no',
  source: 'a source',
};

/** Drops the requirement references a template's own words carry for its authors: "(R41.3)". */
const plain = (text: string) => text.replace(/\s*\((?:R\d+(?:\.\d+)*(?:,\s*)?)+\)/g, '').trim();
const sentence = (text: string) => (/[.!?]$/.test(text) ? text : `${text}.`);

/** What a type asks for, in the template's order (console.md, a type's page). */
export function typeFacts(type: ItemType, words: TemplateWords | null, procedure: string): {label: string; value: string}[] {
  const facts: {label: string; value: string}[] = [];
  if (words?.description) facts.push({label: 'For', value: sentence(plain(words.description))});
  facts.push({label: 'Done needs', value: doneNeeds(type)});
  if (words?.doneWhen.length) facts.push({label: 'Done when', value: words.doneWhen.map((one) => sentence(plain(one))).join(' ')});
  if (type.fields.length) facts.push({label: 'Fields', value: type.fields.map((field) => `${field.label}${field.required ? ' (required)' : ''}, ${VALUE_KINDS[field.value_kind] ?? field.value_kind.replace(/_/g, ' ')}`).join('; ')});
  if (type.sections.length) facts.push({label: 'Sections', value: type.sections.map((section) => `${section.label}${section.required ? ' (required)' : ''}`).join(', ')});
  if (type.result_kinds.length) facts.push({label: 'Results', value: type.result_kinds.map((kind) => kind.replace(/_/g, ' ')).join(', ')});
  facts.push({label: 'Procedure', value: procedure});
  return facts;
}

/** One step of a playbook as its page lists it. */
export interface StepRow {
  readonly number: number;
  readonly name: string;
  /** "The requester", "Someone who does research, optional". */
  readonly who: string;
  readonly optional: boolean;
  /** What it closes with: "At least 1 finding", "A fact check of each finding", "Its criteria". */
  readonly closes: string;
  /** "Done, then 3. Collect sources · Changes requested, back to 5. Extract findings with citations". */
  readonly next: string;
}

interface StepDocument {
  readonly key?: string;
  readonly name?: string;
  readonly performer?: {readonly role?: string; readonly capability?: string};
  readonly optional?: boolean;
  readonly results?: readonly {readonly kind: string; readonly min?: number}[];
  readonly checks?: readonly {readonly kind: string; readonly on?: string; readonly min?: number}[];
  readonly approvals?: readonly {readonly count: number; readonly role: string}[];
  readonly transitions?: readonly {readonly on: string; readonly to: string}[];
}

const ROLES: Record<string, string> = {requester: 'The requester', maintainer: 'A maintainer', lead: 'A lead', contributor: 'A contributor'};
const CAPABILITIES: Record<string, string> = {research: 'does research', review: 'reviews', writing: 'writes', analysis: 'analyzes data', software: 'writes software', data: 'works with data'};

function performerWords(step: StepDocument): string {
  const role = step.performer?.role;
  const capability = step.performer?.capability;
  const who = role ? (ROLES[role] ?? capitalize(role.replace(/_/g, ' '))) : capability ? `Someone who ${CAPABILITIES[capability] ?? `does ${capability.replace(/_/g, ' ')}`}` : 'Anyone in the project';
  return step.optional ? `${who}, optional` : who;
}

function closesWords(step: StepDocument): string {
  const results = (step.results ?? []).map((result) => `at least ${count(result.min ?? 1, result.kind.replace(/_/g, ' '))}`);
  const needs = needsList({required_checks: [...(step.checks ?? [])], required_approvals: [...(step.approvals ?? [])] as ItemType['required_approvals']});
  const all = [...results, ...needs];
  return all.length ? capitalize(listOf(all)) : 'Its criteria';
}

/** A playbook's steps in their declared order, from its document (meta-schema baton:meta/playbook@1). */
export function playbookSteps(document: Record<string, unknown> | null | undefined): StepRow[] {
  const steps = (Array.isArray(document?.['steps']) ? document['steps'] : []) as StepDocument[];
  const numbers = new Map(steps.map((step, index) => [step.key, {number: index + 1, name: step.name ?? step.key ?? ''}]));
  return steps.map((step, index) => {
    const outcomes = (step.transitions ?? []).map((transition, at) => {
      const outcome = capitalize(transition.on.replace(/_/g, ' '));
      if (transition.to === 'end') return `${outcome} ends the run`;
      const target = numbers.get(transition.to);
      if (!target) return outcome;
      const back = target.number <= index + 1;
      return `${outcome}${at === 0 && !back ? ', then' : back ? ', back to' : ', then'} ${target.number}. ${target.name}`;
    });
    return {number: index + 1, name: step.name ?? step.key ?? `Step ${index + 1}`, who: performerWords(step), optional: !!step.optional, closes: closesWords(step), next: outcomes.join(' · ')};
  });
}

/** One version as the Versions card lists it. */
export interface VersionRow {
  readonly version: number;
  readonly label: string;
  readonly state: 'current' | 'withdrawn' | 'older';
  readonly line: string;
}

const DAY: Intl.DateTimeFormatOptions = {month: 'short', day: 'numeric'};

function day(iso: string, now: Date, zone: string): string {
  const date = new Date(iso);
  const options: Intl.DateTimeFormatOptions = Math.abs(now.getTime() - date.getTime()) > 365 * 24 * 3600 * 1000 ? {...DAY, year: 'numeric'} : DAY;
  return new Intl.DateTimeFormat('en-US', {...options, timeZone: zone}).format(date);
}

/** The versions, newest first as listSchemaVersions answers: who published each and when, a withdrawn one with its fix. */
export function versionRows(versions: readonly SchemaVersion[], current: number, now: Date, zone: string): VersionRow[] {
  return versions.map((version) => {
    if (version.withdrawn_at) {
      const fixed = version.withdrawn_by ? refParts(version.withdrawn_by)?.version : null;
      // A reason is quoted with its author, the member who withdrew the version (D436).
      const author = version.withdraw_reason?.author?.display_name;
      const reason = version.withdraw_reason?.text ? `: “${version.withdraw_reason.text}”${author ? ` ${author}` : ''}` : '';
      // The chip says Withdrawn; the line says when, by which fix and why.
      return {version: version.version, label: `Version ${version.version}`, state: 'withdrawn', line: `${fixed ? `Fixed by version ${fixed}` : 'Withdrawn'} on ${day(version.withdrawn_at, now, zone)}${reason}`};
    }
    const by = version.published_by?.display_name ?? (version.namespace === 'baton' ? 'baton' : 'Someone');
    return {version: version.version, label: `Version ${version.version}`, state: version.version === current ? 'current' : 'older', line: `${by}, ${day(version.published_at, now, zone)}`};
  });
}

/** A registry document's kind, as listSchemas names it. */
export type RegistryKind = SchemaVersion['kind'];

/**
 * The registry's kinds in the order people read them: the definitions an organization publishes, then baton's payload
 * schemas, then the meta-schemas. listSchemas answers in key order, which would put Briefing first.
 */
const REGISTRY_KINDS: readonly RegistryKind[] = ['item-type', 'playbook', 'result-kind', 'check-kind', 'evidence-kind', 'capability', 'handoff-package', 'briefing', 'journal-payload', 'live-event', 'webhook', 'mcp-tool', 'hook-event', 'meta'];
const KIND_WORDS: Record<RegistryKind, string> = {
  'item-type': 'Item type',
  playbook: 'Playbook',
  'result-kind': 'Result kind',
  'check-kind': 'Check kind',
  'evidence-kind': 'Evidence kind',
  capability: 'Capability',
  'handoff-package': 'Handoff package',
  briefing: 'Briefing',
  'journal-payload': 'Journal payload',
  'live-event': 'Live event',
  webhook: 'Webhook',
  'mcp-tool': 'MCP tool',
  'hook-event': 'Hook event',
  meta: 'Meta-schema',
};
/** baton's payload schemas: built from its contracts at start, so they change only with a release (ADR 0033). */
const PAYLOAD_KINDS = new Set<RegistryKind>(['handoff-package', 'briefing', 'journal-payload', 'live-event', 'webhook', 'mcp-tool', 'hook-event']);

export const kindWords = (kind: RegistryKind): string => KIND_WORDS[kind] ?? capitalize(kind.replace(/-/g, ' '));
export const isPayloadSchema = (kind: RegistryKind): boolean => PAYLOAD_KINDS.has(kind);
/** The kinds in the registry's reading order. */
export const registryKinds = (versions: readonly SchemaVersion[]): RegistryKind[] => REGISTRY_KINDS.filter((kind) => versions.some((one) => one.kind === kind));

/** One document by its name: a version of the same definition is the same document. */
const nameOf = (version: SchemaVersion) => `${version.namespace}:${version.kind}/${version.name}${version.project ? `#${version.project}` : ''}`;

/** The registry in its reading order: kind, the organization's own before the built-in ones, name, newest version first. */
export function registryInOrder(versions: readonly SchemaVersion[]): SchemaVersion[] {
  const rank = (kind: RegistryKind) => {
    const at = REGISTRY_KINDS.indexOf(kind);
    return at < 0 ? REGISTRY_KINDS.length : at;
  };
  const own = (one: SchemaVersion) => (one.namespace === 'org' ? 0 : 1);
  return [...versions].sort((a, b) => rank(a.kind) - rank(b.kind) || own(a) - own(b) || a.name.localeCompare(b.name) || b.version - a.version);
}

/** "56 definitions: 53 built in and 3 of Acme’s", counting one per document whatever versions are listed. */
export function registryContext(versions: readonly SchemaVersion[], organization: string): string {
  const names = new Map(versions.map((one) => [nameOf(one), one]));
  const own = [...names.values()].filter((one) => one.namespace === 'org').length;
  const builtIn = names.size - own;
  if (!own) return `${organization} uses the ${builtIn} built-in ${builtIn === 1 ? 'definition' : 'definitions'}`;
  return `${count(names.size, 'definition')}: ${builtIn} built in and ${own} of ${possessive(organization)}`;
}

/** "Version 3, Dec 20"; a withdrawn one says when and by which version it was fixed. */
export function registryVersionWords(version: SchemaVersion, now: Date, zone: string): string {
  if (!version.withdrawn_at) return `Version ${version.version}, ${day(version.published_at, now, zone)}`;
  const fixed = version.withdrawn_by ? refParts(version.withdrawn_by)?.version : null;
  return `Version ${version.version}, withdrawn ${day(version.withdrawn_at, now, zone)}${fixed ? `, fixed by version ${fixed}` : ''}`;
}

/** Where a document comes from: built in, the organization, or the project a project playbook belongs to. */
export function registryFrom(version: SchemaVersion, organization: string, projectName: (id: string) => string | null): string {
  if (version.project) return projectName(version.project) ?? 'A project';
  return version.namespace === 'org' ? organization : 'Built in';
}

/** What the list says when its filters leave nothing: "No playbook from Acme", "Nothing built in", "No item type". */
export function noRegistryMatch(kind: RegistryKind | null, from: 'baton' | 'org' | null, organization: string): string {
  const noun = kind ? kindWords(kind) : null;
  const what = noun ? `No ${/^[A-Z]{2}/.test(noun) ? noun : noun.charAt(0).toLowerCase() + noun.slice(1)}` : 'Nothing';
  if (!from) return noun ? what : 'No definition yet';
  return from === 'org' ? `${what} from ${organization}` : `${what} built in`;
}
