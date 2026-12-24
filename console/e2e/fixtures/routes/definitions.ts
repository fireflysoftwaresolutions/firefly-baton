// The Types and playbooks pages for the fixture world, read only: one item type (getItemType), the playbooks and one
// playbook with its document (listPlaybooks, getPlaybook), the versions of a definition (listSchemaVersions) and the
// registry's documents (listSchemas), and the editor's check (validateAgainstSchema). The item types list and a
// template's document are answered by create-item.ts. Every other request falls through.
import {readFileSync, readdirSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';
import type {SchemaVersion} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule} from '../server.ts';
import {PLAYBOOKS, summaryOf, versionsOf} from '../worlds/definitions.ts';
import {DOCUMENTS, typeOf} from './create-item.ts';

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

/** Every version of every document, in listSchemas' order: kind, namespace, name, the newest version first. */
function registry(): SchemaVersion[] {
  const types = DOCUMENTS.flatMap((one) => versionsOf('item-type', one.key, {ref: one.ref, title: one.title, version: one.version}));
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

const definitions: RouteModule = ({path, method, url, json, problem, scenario, body}) => {
  if (path === '/v1/schemas:validate' && method === 'POST') return validate(body, json);
  if (method !== 'GET') return false;
  const type = /^\/v1\/item-types\/([a-z][a-z0-9-]*)$/.exec(path);
  if (type) {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    const found = DOCUMENTS.find((one) => one.key === type[1]);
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
    const all = registry();
    // latest: the newest version of each name that is not withdrawn.
    const items = url.searchParams.get('latest') === 'true' ? all.filter((one) => !one.withdrawn_at && !all.some((other) => other !== one && !other.withdrawn_at && other.kind === one.kind && other.namespace === one.namespace && other.name === one.name && other.version > one.version)) : all;
    return (json(200, {items, next_cursor: null}), true);
  }
  const versions = /^\/v1\/schemas\/(item-type|playbook)\/([a-z][a-z0-9_-]*)\/versions$/.exec(path);
  if (versions) {
    const namespace = url.searchParams.get('namespace');
    const kind = versions[1] as 'item-type' | 'playbook';
    const document =
      kind === 'item-type'
        ? DOCUMENTS.filter((one) => one.key === versions[2]).map((one) => ({ref: one.ref, title: one.title, version: one.version}))[0]
        : PLAYBOOKS.find((one) => one.name === versions[2]);
    if (!document || (namespace && !document.ref.startsWith(`${namespace}:`))) return (problem(404, 'not-found'), true);
    return (json(200, {items: versionsOf(kind, versions[2], document), next_cursor: null}), true);
  }
  return false;
};

export default definitions;
