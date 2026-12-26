import {count, listOf, type ItemType, type Plan, type WorkItemCreate} from 'baton-ui';

/** The kinds of work in the order the dialog offers them: non-code work first, software last, then the organization's. */
const GROUPS: readonly {readonly label: string; readonly keys: readonly string[]}[] = [
  {label: 'Research and writing', keys: ['research', 'document', 'review', 'decision', 'deliverable']},
  {label: 'Data', keys: ['analysis', 'data']},
  {label: 'Any work', keys: ['task']},
  {label: 'Software', keys: ['feature', 'bug', 'spike']},
];

/** The built-in kinds of work in that order, for every list ordered by the kind it serves. */
export const KIND_ORDER: readonly string[] = GROUPS.flatMap((group) => group.keys);

export interface KindGroup {
  readonly label: string;
  readonly types: readonly ItemType[];
}

/**
 * The Kind of work select's groups: Research and writing, Data, Any work and Software for the built-in types, then
 * "Acme's types" for the organization's own; hidden types are left out.
 */
export function kindGroups(types: readonly ItemType[], organization: string): KindGroup[] {
  const shown = types.filter((type) => !type.hidden);
  const builtIn = new Map(shown.filter((type) => type.built_in).map((type) => [type.key, type]));
  const groups: KindGroup[] = GROUPS.map((group) => ({label: group.label, types: group.keys.flatMap((key) => builtIn.get(key) ?? [])}));
  const placed = new Set(GROUPS.flatMap((group) => group.keys));
  const otherBuiltIn = shown.filter((type) => type.built_in && !placed.has(type.key));
  if (otherBuiltIn.length) groups.push({label: 'More kinds', types: otherBuiltIn});
  const own = shown.filter((type) => !type.built_in).sort((a, b) => a.name.localeCompare(b.name));
  if (own.length) groups.push({label: `${organization}’s types`, types: own});
  return groups.filter((group) => group.types.length);
}

/** The kind the dialog opens on: the project's default (New work items are…), else Research, else the first kind. */
export function openingKind(groups: readonly KindGroup[], projectDefault: string | null | undefined): string | null {
  const all = groups.flatMap((group) => group.types);
  return (all.find((type) => type.key === projectDefault) ?? all.find((type) => type.key === 'research') ?? all[0])?.key ?? null;
}

export type PartKind = 'section' | 'text' | 'long_text' | 'number' | 'date' | 'choice' | 'member' | 'uri' | 'boolean';

/** One part of an item type's template: a description section or a typed field, as the form asks for it. */
export interface TemplatePart {
  /** `section:<name>` or `field:<name>`: a section and a field may share a name. */
  readonly key: string;
  readonly name: string;
  readonly label: string;
  readonly kind: PartKind;
  readonly required: boolean;
  readonly choices: readonly string[];
  readonly maxLength: number;
}

export function partsOf(type: ItemType): {required: TemplatePart[]; optional: TemplatePart[]} {
  const sections: TemplatePart[] = type.sections.map((section) => ({
    key: `section:${section.name}`,
    name: section.name,
    label: section.label,
    kind: 'section',
    required: section.required,
    choices: [],
    maxLength: 20_000,
  }));
  const fields: TemplatePart[] = type.fields.map((field) => ({
    key: `field:${field.name}`,
    name: field.name,
    label: field.label,
    kind: field.value_kind,
    required: field.required,
    choices: field.choices ?? [],
    maxLength: field.max_length ?? (field.value_kind === 'long_text' ? 20_000 : 500),
  }));
  const all = [...sections, ...fields];
  return {required: all.filter((part) => part.required), optional: all.filter((part) => !part.required)};
}

/** "More from the research template: Scope, Sources to use, Due". */
export function moreLabel(type: ItemType, optional: readonly TemplatePart[]): string {
  return `More from the ${type.name.toLowerCase()} template: ${optional.map((part) => part.label).join(', ')}`;
}

const CHECKS: Record<string, string> = {fact_check: 'fact check', peer_review: 'peer review', data_validation: 'data validation'};
const article = (word: string) => (/^[aeiou]/i.test(word) ? 'an' : 'a');
const words = (key: string) => key.replace(/[_-]+/g, ' ');

/** What done needs, each in plain words: "a peer review of each document version", "1 approval by a maintainer". */
export function needsList(type: Pick<ItemType, 'required_checks' | 'required_approvals'>): string[] {
  const needs: string[] = [];
  for (const check of type.required_checks) {
    const name = CHECKS[check.kind] ?? words(check.kind);
    const min = check.min ?? 1;
    const what = min > 1 ? `${min} ${name}s` : `${article(name)} ${name}`;
    needs.push(check.on ? `${what} of each ${words(check.on)}` : what);
  }
  for (const approval of type.required_approvals) {
    const by = approval.role === 'maintainer' || approval.role === 'lead' ? ` by ${article(approval.role)} ${approval.role}` : '';
    needs.push(`${count(approval.count, 'approval')}${by}`);
  }
  return needs;
}

/** What done needs, in plain words: "It needs a peer review and 1 approval." Null when it needs nothing. */
export function needsLine(type: ItemType): string | null {
  const needs = needsList(type);
  return needs.length ? `It needs ${listOf(needs)}.` : null;
}

/** The template document's own words: what the kind is for, and when it is done. */
export interface TemplateWords {
  readonly description: string | null;
  readonly doneWhen: readonly string[];
}

/** Reads the words a registry document gives its kind, without the requirement references meant for its authors. */
export function templateWords(document: Record<string, unknown> | null | undefined): TemplateWords {
  const plain = (text: string) => text.replace(/\s*\((?:R\d+(?:\.\d+)*(?:,\s*)?)+\)/g, '').trim();
  const description = typeof document?.['description'] === 'string' ? plain(document['description']) : null;
  const done = Array.isArray(document?.['done_when']) ? (document['done_when'] as unknown[]).filter((one): one is string => typeof one === 'string').map(plain) : [];
  return {description: description || null, doneWhen: done};
}

/**
 * The hint under Kind of work: the template's description and its done-when, then what done needs, so nobody learns
 * it from a refusal later. "Answer a question from sources. Done when every finding has at least one citation. It
 * needs a fact check of each finding."
 */
export function kindHint(type: ItemType, found: TemplateWords | null): string {
  const lines: string[] = [];
  if (found?.description) lines.push(/[.!?]$/.test(found.description) ? found.description : `${found.description}.`);
  // The type's own done-when (the criteria a new item starts with) wins over the template document's words.
  const doneWhen = type.done_when?.length ? type.done_when : (found?.doneWhen ?? []);
  if (doneWhen.length) {
    // Each criterion continues the sentence, so it starts lower case, except an acronym ("EU volumes are in").
    const lower = (one: string) => (/^[A-Z]{2,}\b/.test(one) ? one : one.charAt(0).toLowerCase() + one.slice(1));
    const done = doneWhen.map((one) => lower(one.replace(/\.$/, ''))).join('; ');
    lines.push(`Done when ${done}.`);
  }
  const needs = needsLine(type);
  if (needs) lines.push(needs);
  return lines.join(' ') || `A ${type.name.toLowerCase()} work item.`;
}

/** The message under a required part left empty: "Write the question this research answers." */
export function missingMessage(part: TemplatePart, type: ItemType): string {
  const label = part.label.toLowerCase();
  if (part.name === 'question') return `Write the question this ${type.name.toLowerCase()} answers.`;
  switch (part.kind) {
    case 'uri':
      return `Add the ${label}’s link.`;
    case 'date':
      return `Pick its ${label} date.`;
    case 'choice':
    case 'member':
      return `Choose its ${label}.`;
    case 'number':
      return `Give its ${label}.`;
    default:
      return `Write its ${label}.`;
  }
}

/** "Due at 00:00 the next day in Madrid, the project’s time zone." */
export function dateHint(zone: string | null | undefined): string {
  if (!zone) return 'Due at 00:00 the next day in the organization’s time zone';
  const city = zone.split('/').at(-1)!.replace(/_/g, ' ');
  return `Due at 00:00 the next day in ${city}, the project’s time zone`;
}

/** Who does it, as the dialog holds it: nobody yet, the reader, a person, a team, or an agent with its person. */
export type WhoChoice =
  | {readonly kind: 'nobody'}
  | {readonly kind: 'me'; readonly member: string; readonly name: string}
  | {readonly kind: 'person'; readonly member: string; readonly name: string; readonly away?: string | null}
  | {readonly kind: 'team'; readonly team: string; readonly name: string}
  | {readonly kind: 'agent'; readonly agent: string; readonly name: string; readonly person: string};

/** The hint under Who does it: what happens to the item, in the project's words. */
export function whoHint(who: WhoChoice, project: string): string {
  switch (who.kind) {
    case 'nobody':
      return `It waits in Nobody yet; anyone in ${project} can take it.`;
    case 'me':
      return 'It goes on your lane.';
    case 'team':
      return 'The first member to take it holds it.';
    case 'agent':
      return `${who.name} works on it; ${who.person} is told and finds it on their lane.`;
    case 'person':
      return who.away ? `${who.name} is ${who.away.charAt(0).toLowerCase()}${who.away.slice(1)}; it waits in their inbox until then.` : `${who.name} is told and finds it in their inbox and on their lane.`;
  }
}

/** The line under Plan, Milestone and Priority: who answers for the item, and who is told. */
export function accountableLine(plan: Plan | null): string {
  if (!plan) return 'In no plan, nobody answers for it until someone sets its accountable.';
  const accountable = plan.settings?.default_accountable;
  const owner = plan.owner?.display_name;
  const told = owner ? `Its owner, ${owner}, and its watchers are told.` : 'Its watchers are told.';
  if (accountable) return `${accountable.display_name} answers for it, as the plan’s default accountable. ${owner && accountable.id === plan.owner?.id ? 'Its owner and its watchers are told.' : told}`;
  return `The plan has no default accountable, so nobody answers for it until someone sets one. ${told}`;
}

/** Whether the reader may add work to a plan: its owner, a maintainer or an admin (R26.9). */
export function mayAddTo(plan: Plan, reader: string | null, maintainer: boolean, admin: boolean): boolean {
  return admin || maintainer || (!!reader && plan.owner?.id === reader);
}

/** The toast once it is added: "Added IT fees to Ready, with nobody on it yet." */
export function addedToast(title: string, state: 'ready' | 'backlog', who: WhoChoice): string {
  if (state === 'backlog') return `Added ${title} to Backlog.`;
  switch (who.kind) {
    case 'nobody':
      return `Added ${title} to Ready, with nobody on it yet.`;
    case 'me':
      return `Added ${title} to Ready, on your lane.`;
    case 'team':
      return `Added ${title} to Ready, for the ${who.name}.`;
    case 'agent':
      return `Added ${title} to Ready, for ${who.person} · ${who.name.split(' · ').at(-1)}.`;
    case 'person':
      return `Added ${title} to Ready, for ${who.name}.`;
  }
}

export interface AddItemForm {
  readonly project: string;
  readonly type: ItemType;
  readonly title: string;
  readonly values: ReadonlyMap<string, string | boolean>;
  readonly who: WhoChoice;
  readonly plan: string | null;
  readonly milestone: string | null;
  readonly priority: 'high' | 'normal' | 'low';
  readonly state: 'ready' | 'backlog';
}

/** Whether a part has something in it: text with a character other than space, or a box ticked. */
export function filled(value: string | boolean | undefined): boolean {
  return typeof value === 'boolean' ? value : !!value && value.trim().length > 0;
}

/**
 * The createItem body (POST /v1/items): the template version the form follows, its sections in `description` and
 * its typed fields in `fields`, only those filled in; a date field named due is also the item's due date.
 */
export function createBody(form: AddItemForm): WorkItemCreate {
  const {required, optional} = partsOf(form.type);
  const sections: Record<string, string> = {};
  const fields: Record<string, unknown> = {};
  for (const part of [...required, ...optional]) {
    const value = form.values.get(part.key);
    if (!filled(value)) continue;
    if (part.kind === 'section') sections[part.name] = (value as string).trim();
    else if (part.kind === 'number') fields[part.name] = Number(value);
    else fields[part.name] = typeof value === 'string' ? value.trim() : value;
  }
  const body: WorkItemCreate = {
    project: form.project,
    type: form.type.key,
    template: form.type.template,
    title: form.title.trim(),
    state: form.state,
    priority: form.priority,
  };
  if (form.plan) body.plan = form.plan;
  if (form.milestone) body.milestone = form.milestone;
  if (form.who.kind === 'me' || form.who.kind === 'person') body.assignee_member = form.who.member;
  else if (form.who.kind === 'team') body.assignee_team = form.who.team;
  else if (form.who.kind === 'agent') body.assignee_agent = form.who.agent;
  // The template names its own sections; the contract's ItemDescription still lists only the built-in software ones.
  if (Object.keys(sections).length) body.description = sections as WorkItemCreate['description'];
  if (Object.keys(fields).length) body.fields = fields;
  const due = form.type.fields.find((field) => field.name === 'due' && field.value_kind === 'date');
  if (due && typeof fields['due'] === 'string') body.due_date = fields['due'];
  return body;
}

/** Which form control a refusal's JSON pointer names: `/title`, `/plan`, `/fields/due`, `/description/question`. */
export function controlOf(pointer: string): string | null {
  const [, head, name] = pointer.split('/');
  if (head === 'fields' && name) return `field:${name}`;
  if (head === 'description' && name) return `section:${name}`;
  if (head === 'title' || head === 'plan' || head === 'milestone' || head === 'priority' || head === 'state') return head;
  if (head === 'assignee_member' || head === 'assignee_team' || head === 'assignee_agent') return 'who';
  return null;
}

/** The parts both kinds share keep what was typed when the kind changes; the rest goes. */
export function keptValues(values: ReadonlyMap<string, string | boolean>, to: ItemType): Map<string, string | boolean> {
  const {required, optional} = partsOf(to);
  const keys = new Set([...required, ...optional].map((part) => part.key));
  return new Map([...values].filter(([key]) => keys.has(key)));
}

/** The parts a newer template version adds, marked New when the form follows it. */
export function newParts(before: ItemType, after: ItemType): Set<string> {
  const old = partsOf(before);
  const known = new Set([...old.required, ...old.optional].map((part) => part.key));
  const now = partsOf(after);
  return new Set([...now.required, ...now.optional].map((part) => part.key).filter((key) => !known.has(key)));
}
