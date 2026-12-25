// Adding a work item (createItem) and what the dialog reads first: the organization's item types with their
// current templates (listItemTypes) and a template's own document (getSchemaVersion, kind item-type). The built-in
// types are the registry's documents in contracts/schemas/item-types; Acme adds its own Market brief. A new item
// lands on the EU fee launch board as a card. Every other request falls through (false).
import {readFileSync, readdirSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';
import type {BoardCard, ItemType, WorkItem} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {at, members, teams, type Person} from '../world.ts';
import {definitionChanges} from '../worlds/definitions.ts';
import {launchItem} from '../worlds/items.ts';
import {plansState} from '../worlds/plans.ts';
import {MOVES, workState} from '../worlds/work.ts';

const TYPES_DIR = join(dirname(fileURLToPath(import.meta.url)), '../../../../contracts/schemas/item-types');
const LAUNCH = 'prj_eu_fee_launch';
const TODAY = '2026-12-21';

export interface TemplateDocument {
  ref: string;
  title: string;
  description: string;
  key: string;
  prefix: string;
  built_in: boolean;
  version: number;
  fields: ItemType['fields'];
  sections: ItemType['sections'];
  done_when: string[];
  required_checks: ItemType['required_checks'];
  required_approvals: ItemType['required_approvals'];
  result_kinds: string[];
  procedure: string;
}

/** The registry's built-in item type documents, as published (version 1 of each). */
const BUILT_IN: TemplateDocument[] = readdirSync(TYPES_DIR)
  .filter((name) => name.endsWith('.v1.json'))
  .sort()
  .map((name) => JSON.parse(readFileSync(join(TYPES_DIR, name), 'utf8')) as TemplateDocument);

/** Acme's own type: a short brief on one market, with the market and its audience. */
const MARKET_BRIEF: TemplateDocument = {
  ref: 'org:item-type/market-brief@1',
  title: 'Market brief',
  description: 'A two-page brief on one market for the pricing board.',
  key: 'market-brief',
  prefix: 'MB',
  built_in: false,
  version: 1,
  fields: [{name: 'market', label: 'Market', value_kind: 'text', required: true}],
  sections: [{name: 'summary', label: 'Summary', required: false}],
  done_when: ['The brief is approved by the pricing lead.'],
  required_checks: [],
  required_approvals: [{count: 1, role: 'lead'}],
  result_kinds: ['document'],
  procedure: 'baton:playbook/single-step@1',
};

/** Every item type document of Acme's registry, built in first; the Types and playbooks pages read them too. */
export const DOCUMENTS = [...BUILT_IN, MARKET_BRIEF];

/** Market brief's version 2 in definition-withdrawable: a peer's review instead of the lead's approval. */
const MARKET_BRIEF_FIX: TemplateDocument = {
  ...MARKET_BRIEF,
  ref: 'org:item-type/market-brief@2',
  version: 2,
  done_when: ['A peer reviewed the brief.'],
  required_checks: [{kind: 'peer_review', on: 'document', min: 1}],
  required_approvals: [],
};

/** The version Lea published of a type while an admin edited it (definition-stale): one more done-when criterion. */
const meanwhileOf = (current: TemplateDocument): TemplateDocument => ({
  ...current,
  ref: `org:item-type/${current.key}@${current.version + 1}`,
  version: current.version + 1,
  built_in: false,
  done_when: [...current.done_when, 'Every source is dated.'],
});

/** Who published an Acme version and when, where a scenario adds it; the others are Omar's (worlds/definitions.ts). */
export function publishedOf(document: TemplateDocument): {at: string; by: Person} | undefined {
  if (document === MARKET_BRIEF_FIX) return {at: '2026-12-20T16:40:00Z', by: 'omar'};
  return document.ref.startsWith('org:') && document !== MARKET_BRIEF && document.version > 1 ? {at: at(-3), by: 'lea'} : undefined;
}

/**
 * Every version of a type, newest first, as the scenario holds them: Market brief's version 2, which fixes version 1,
 * in definition-withdrawable; the version Lea published meanwhile, in definition-stale once an admin's publish met it.
 */
export function typeVersions(key: string, scenario: Scenario): TemplateDocument[] {
  const current = DOCUMENTS.find((one) => one.key === key);
  if (!current) return [];
  if (scenario === 'definition-withdrawable' && current === MARKET_BRIEF) return [MARKET_BRIEF_FIX, current];
  if (scenario === 'definition-stale' && definitionChanges.meanwhile.has(key)) return [meanwhileOf(current), current];
  return [current];
}

/** The current document of every type in the scenario: each type's newest version. */
export const documentsOf = (scenario: Scenario): TemplateDocument[] => DOCUMENTS.map((one) => typeVersions(one.key, scenario)[0]);

export function typeOf(document: TemplateDocument): ItemType {
  return {
    key: document.key,
    name: document.title,
    prefix: document.prefix,
    built_in: document.built_in,
    hidden: false,
    template: document.ref,
    fields: document.fields,
    sections: document.sections,
    required_checks: document.required_checks,
    required_approvals: document.required_approvals,
    result_kinds: document.result_kinds,
    procedure: document.procedure,
    version: document.version,
  };
}

let created = 0;
export function reset(): void {
  created = 0;
}

const filled = (value: unknown) => (typeof value === 'string' ? value.trim().length > 0 : value !== undefined && value !== null && value !== false);

const createItem: RouteModule = async ({path, method, url, json, problem, reader, scenario, body, emit}) => {
  if (path === '/v1/item-types' && method === 'GET') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    json(200, documentsOf(scenario).map(typeOf));
    return true;
  }
  const schema = /^\/v1\/schemas\/item-type\/([a-z][a-z0-9_-]*)\/versions\/(\d+)$/.exec(path);
  if (schema && method === 'GET') {
    const namespace = url.searchParams.get('namespace') ?? 'org';
    const document = typeVersions(schema[1], scenario).find((one) => one.version === Number(schema[2]) && one.ref.startsWith(`${namespace}:`));
    if (!document) return (problem(404, 'not-found'), true);
    json(200, {ref: document.ref, namespace, kind: 'item-type', name: document.key, version: document.version, title: document.title, digest: '0'.repeat(64), published_at: '2026-11-02T09:00:00Z', published_by: null, document});
    return true;
  }
  if (path !== '/v1/items' || method !== 'POST') return false;

  const input = (await body()) as {
    project?: string;
    type?: string;
    template?: string;
    title?: string;
    state?: 'ready' | 'backlog';
    priority?: BoardCard['priority'];
    plan?: string;
    milestone?: string;
    assignee_member?: string;
    assignee_team?: string;
    assignee_agent?: string;
    due_date?: string;
    description?: Record<string, string>;
    fields?: Record<string, unknown>;
  };
  const document = DOCUMENTS.find((one) => one.ref === input.template || (!input.template && one.key === input.type));
  if (!document) return (problem(422, 'validation', {errors: [{pointer: '/type', message: 'Choose a kind of work Acme defines.'}]}), true);
  if (reader === 'ida') return (problem(403, 'forbidden'), true);
  const errors: {pointer: string; message: string}[] = [];
  const title = (input.title ?? '').trim();
  if (!title || title.length > 200) errors.push({pointer: '/title', message: 'Write a title of 1 to 200 characters.'});
  for (const section of document.sections) if (section.required && !filled(input.description?.[section.name])) errors.push({pointer: `/description/${section.name}`, message: `Write its ${section.label.toLowerCase()}.`});
  for (const field of document.fields) {
    const value = input.fields?.[field.name];
    if (field.required && !filled(value)) errors.push({pointer: `/fields/${field.name}`, message: `Give its ${field.label.toLowerCase()}.`});
    else if (field.value_kind === 'date' && typeof value === 'string' && value <= TODAY) errors.push({pointer: `/fields/${field.name}`, message: `${field.label} must be a date after today.`});
  }
  if (errors.length) return (problem(422, 'validation', {errors}), true);
  // Only the plan's owner, a maintainer or an admin adds work to a plan (R26.9).
  if (input.plan) {
    const plan = plansState.world.plans.find((one) => one.id === input.plan);
    const me = members[reader];
    if (!plan || (plan.owner?.id !== me.id && me.org_role !== 'admin')) return (problem(403, 'forbidden', {detail: 'Only the plan’s owner, a maintainer or an admin adds work to this plan.'}), true);
  }

  created += 1;
  const id = `${document.prefix}-iinew${String(created).padStart(6, '0')}`;
  const person = (Object.keys(members) as Person[]).find((one) => members[one].id === input.assignee_member);
  const team = teams.find((one) => one.id === input.assignee_team);
  const state = input.state ?? 'ready';
  const milestone = input.milestone ? workState.cards.find((card) => card.milestone?.id === input.milestone)?.milestone : null;
  const plan = input.plan ? plansState.world.plans.find((one) => one.id === input.plan) : null;
  const card: BoardCard = {
    id,
    title,
    type: document.key,
    source: null,
    state,
    responsible: person
      ? {kind: 'person', member: {id: members[person].id, display_name: members[person].display_name}, team: null, agent: null}
      : team
        ? {kind: 'team', member: null, team: {id: team.id, name: team.name}, agent: null}
        : null,
    lock_holder: null,
    priority: input.priority ?? 'normal',
    due_date: input.due_date ?? null,
    overdue: false,
    blocked_by: [],
    milestone: milestone ?? null,
    plan: plan ? {id: plan.id, title: plan.title} : null,
    labels: [],
    more_labels: 0,
    steps: null,
    marks: [],
    take_requested: false,
    rank: `z${String(created).padStart(4, '0')}`,
    version: 1,
    moves: MOVES[state],
  };
  if (input.project === LAUNCH) workState.cards = [...workState.cards, card];
  const item: WorkItem = {...launchItem(card), template: document.ref, fields: input.fields ?? {}, version: 1};
  emit('item.created', `item:${id}`, input.project ?? null);
  json(201, item);
  return true;
};

export default createItem;
