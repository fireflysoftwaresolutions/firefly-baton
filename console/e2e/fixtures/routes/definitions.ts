// The Types and playbooks pages for the fixture world: one item type (getItemType), the playbooks and one playbook with
// its document (listPlaybooks, getPlaybook), the versions of a definition (listSchemaVersions) and the registry's
// documents (listSchemas), and the editor's check (validateAgainstSchema). The item types list and a template's
// document are answered by create-item.ts. Two scenarios write: definition-stale answers an admin's publish of a type
// with stale-version once (Lea published meanwhile), then publishes it after hers; definition-withdrawable withdraws a
// version a later one fixes. Every other request falls through, so a publish in any other scenario answers not-found.
import {readFileSync, readdirSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';
import type {SchemaVersion} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteContext, RouteModule, Scenario} from '../server.ts';
import {definitionChanges, PLAYBOOKS, resetDefinitionChanges, summaryOf, versionsOf, withWithdrawal} from '../worlds/definitions.ts';
import {documentsOf, publishedOf, typeOf, typeVersions, type TemplateDocument} from './create-item.ts';

const SCHEMAS = join(dirname(fileURLToPath(import.meta.url)), '../../../../contracts/schemas');
const BUILT = '2026-11-02T09:00:00Z';

/** The built-in documents of the other definition kinds, as contracts/schemas holds them (version 1 of each). */
const OTHERS: SchemaVersion[] = (['result-kinds', 'check-kinds', 'evidence-kinds', 'capabilities'] as const).flatMap((folder) =>
  readdirSync(join(SCHEMAS, folder))
    .filter((name) => name.endsWith('.v1.json'))
    .map((name) => JSON.parse(readFileSync(join(SCHEMAS, folder, name), 'utf8')) as {ref: string; kind: SchemaVersion['kind']; name: string; version: number; title: string; meta: string})
    .map((one) => ({ref: one.ref, namespace: 'baton', kind: one.kind, name: one.name, version: one.version, title: one.title, digest: '3e91c0b4'.padEnd(64, '0'), meta: one.meta, published_at: BUILT, published_by: null}) as SchemaVersion),
);

/** baton's payload schemas, which it builds from its contracts at start. */
const PAYLOADS: SchemaVersion[] = (['handoff-package', 'briefing', 'journal-payload', 'live-event', 'webhook', 'mcp-tool', 'hook-event'] as const).map(
  (kind) => ({ref: `baton:${kind}/${kind}@1`, namespace: 'baton', kind, name: kind, version: 1, title: kind.replace(/-/g, ' '), digest: '3e91c0b4'.padEnd(64, '0'), published_at: BUILT, published_by: null}) as SchemaVersion,
);

/** A type's versions as listSchemaVersions answers them in the scenario, newest first. */
function typeVersionsOf(key: string, scenario: Scenario): SchemaVersion[] {
  return typeVersions(key, scenario).flatMap((one) => versionsOf('item-type', key, {ref: one.ref, title: one.title, version: one.version}, publishedOf(one))).map(withWithdrawal);
}

/** Every version of every document, in listSchemas' order: kind, namespace, name, the newest version first. */
function registry(scenario: Scenario): SchemaVersion[] {
  const types = documentsOf(scenario).flatMap((one) => typeVersionsOf(one.key, scenario));
  const playbooks = PLAYBOOKS.flatMap((one) => versionsOf('playbook', one.name, one));
  return [...types, ...playbooks, ...OTHERS, ...PAYLOADS].sort((a, b) => a.kind.localeCompare(b.kind) || a.namespace.localeCompare(b.namespace) || a.name.localeCompare(b.name) || b.version - a.version);
}

/** The value kinds baton:meta/item-type@1 allows a field, as contracts/schemas/meta/common.schema.json lists them. */
const VALUE_KINDS = (JSON.parse(readFileSync(join(SCHEMAS, 'meta/common.schema.json'), 'utf8')) as {$defs: {value_kind: {enum: string[]}}}).$defs.value_kind.enum;

/** validateAgainstSchema for the editor's check: a field's value kind outside the allowed ones, in the validator's words. */
async function validate(body: () => Promise<Record<string, unknown>>, json: (status: number, payload: unknown) => void): Promise<boolean> {
  const {schema, instance} = (await body()) as {schema: string; instance: {fields?: {value_kind?: string}[]}};
  const errors = (instance.fields ?? []).flatMap((field, at) =>
    field.value_kind && !VALUE_KINDS.includes(field.value_kind) ? [{pointer: `/fields/${at}/value_kind`, message: `'${field.value_kind}' is not one of [${VALUE_KINDS.map((one) => `'${one}'`).join(', ')}]`}] : [],
  );
  json(200, {valid: !errors.length, schema, errors});
  return true;
}

/** updateItemType in definition-stale: the first publish of a type meets the version Lea published meanwhile. */
async function publishType(key: string, current: TemplateDocument, {body, json, problem}: RouteContext): Promise<boolean> {
  const input = (await body()) as {base_version?: number};
  const newest = typeVersions(key, 'definition-stale')[0];
  if (!definitionChanges.meanwhile.has(key) || (input.base_version ?? 0) < newest.version) {
    definitionChanges.meanwhile.add(key);
    problem(409, 'stale-version', {detail: 'Someone published a newer version of this type.'});
    return true;
  }
  const version = newest.version + 1;
  json(200, typeOf({...current, ref: `org:item-type/${key}@${version}`, version, built_in: false}));
  return true;
}

/** withdrawSchemaVersion in definition-withdrawable: an Acme version that a later one fixes, with the reason. */
async function withdraw(kind: string, name: string, version: number, {reader, body, json, problem}: RouteContext): Promise<boolean> {
  const input = (await body()) as {fixed_by?: string; reason?: string};
  const versions = kind === 'item-type' ? typeVersionsOf(name, 'definition-withdrawable') : [];
  const found = versions.find((one) => one.version === version && one.namespace === 'org');
  const fix = versions.find((one) => one.ref === input.fixed_by && one.version > version && !one.withdrawn_at);
  if (!found) return (problem(404, 'not-found'), true);
  if (found.withdrawn_at || !fix) return (problem(409, 'transition-not-allowed', {detail: 'Only a version a later one fixes can be withdrawn.'}), true);
  definitionChanges.withdrawn.set(found.ref, {fixedBy: fix.ref, reason: input.reason ?? '', by: reader, at: new Date().toISOString()});
  json(200, withWithdrawal(found));
  return true;
}

export function reset(): void {
  resetDefinitionChanges();
}

const definitions: RouteModule = (context) => {
  const {path, method, url, json, problem, scenario, body} = context;
  if (path === '/v1/schemas:validate' && method === 'POST') return validate(body, json);
  const patch = /^\/v1\/item-types\/([a-z][a-z0-9-]*)$/.exec(path);
  if (patch && method === 'PATCH' && scenario === 'definition-stale') {
    const current = documentsOf(scenario).find((one) => one.key === patch[1]);
    return current ? publishType(patch[1], current, context) : (problem(404, 'not-found'), true);
  }
  const withdrawn = /^\/v1\/schemas\/(item-type|playbook)\/([a-z][a-z0-9_-]*)\/versions\/(\d+):withdraw$/.exec(path);
  if (withdrawn && method === 'POST' && scenario === 'definition-withdrawable') return withdraw(withdrawn[1], withdrawn[2], Number(withdrawn[3]), context);
  if (method !== 'GET') return false;
  const type = /^\/v1\/item-types\/([a-z][a-z0-9-]*)$/.exec(path);
  if (type) {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    const found = documentsOf(scenario).find((one) => one.key === type[1]);
    return found ? (json(200, typeOf(found)), true) : (problem(404, 'not-found'), true);
  }
  if (path === '/v1/playbooks') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    // listPlaybooks' order: the namespace, then the name.
    const items = PLAYBOOKS.map(summaryOf).sort((a, b) => a.namespace.localeCompare(b.namespace) || a.name.localeCompare(b.name));
    return (json(200, {items, next_cursor: null}), true);
  }
  const playbook = /^\/v1\/playbooks\/(baton|org)\/([a-z][a-z0-9_-]*)$/.exec(path);
  if (playbook) {
    const found = PLAYBOOKS.find((one) => one.name === playbook[2] && one.ref.startsWith(`${playbook[1]}:`));
    return found ? (json(200, {summary: summaryOf(found), digest: '3e91c0b4'.padEnd(64, '0'), document: found}), true) : (problem(404, 'not-found'), true);
  }
  // getSchemaVersion of a playbook version, withdrawn ones included (a run pinned to one reads why).
  const playbookVersion = /^\/v1\/schemas\/playbook\/([a-z][a-z0-9_-]*)\/versions\/(\d+)$/.exec(path);
  if (playbookVersion) {
    const document = PLAYBOOKS.find((one) => one.name === playbookVersion[1] && (!url.searchParams.get('namespace') || one.ref.startsWith(`${url.searchParams.get('namespace')}:`)));
    const found = document ? versionsOf('playbook', playbookVersion[1], document).find((one) => one.version === Number(playbookVersion[2])) : undefined;
    return found ? (json(200, found), true) : (problem(404, 'not-found'), true);
  }
  if (path === '/v1/schemas') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    const all = registry(scenario);
    // latest: the newest version of each name that is not withdrawn.
    const items = url.searchParams.get('latest') === 'true' ? all.filter((one) => !one.withdrawn_at && !all.some((other) => other !== one && !other.withdrawn_at && other.kind === one.kind && other.namespace === one.namespace && other.name === one.name && other.version > one.version)) : all;
    return (json(200, {items, next_cursor: null}), true);
  }
  const versions = /^\/v1\/schemas\/(item-type|playbook)\/([a-z][a-z0-9_-]*)\/versions$/.exec(path);
  if (versions) {
    const namespace = url.searchParams.get('namespace');
    if (versions[1] === 'item-type') {
      // A type's versions in every namespace, newest first: a built-in type's Acme versions come after baton's first.
      const items = typeVersionsOf(versions[2], scenario);
      if (!items.length || (namespace && !items.some((one) => one.namespace === namespace))) return (problem(404, 'not-found'), true);
      return (json(200, {items, next_cursor: null}), true);
    }
    const document = PLAYBOOKS.find((one) => one.name === versions[2]);
    if (!document || (namespace && !document.ref.startsWith(`${namespace}:`))) return (problem(404, 'not-found'), true);
    return (json(200, {items: versionsOf('playbook', versions[2], document), next_cursor: null}), true);
  }
  return false;
};

export default definitions;
