// Acme's registry for the Types and playbooks pages: the built-in playbooks as contracts/playbooks publishes them,
// and Acme's own Vendor due diligence, whose version 1 was withdrawn and fixed by version 2. Test data only.
import {readFileSync, readdirSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';
import type {PlaybookSummary, SchemaVersion} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {ref, type Person} from '../world.ts';

const PLAYBOOKS_DIR = join(dirname(fileURLToPath(import.meta.url)), '../../../../contracts/playbooks');

export interface PlaybookDocument {
  readonly ref: string;
  readonly name: string;
  readonly version: number;
  readonly title: string;
  readonly description: string;
  readonly item_type: string | null;
  readonly steps: readonly {readonly key: string; readonly name?: string; readonly performer?: {readonly capability?: string; readonly role?: string}; readonly [key: string]: unknown}[];
  readonly [key: string]: unknown;
}

const BUILT_IN: PlaybookDocument[] = readdirSync(PLAYBOOKS_DIR)
  .filter((name) => name.endsWith('.v1.json'))
  .map((name) => JSON.parse(readFileSync(join(PLAYBOOKS_DIR, name), 'utf8')) as PlaybookDocument);

/** Acme's own playbook for checking a vendor before a contract: research, a legal reading, then a lead's approval. */
const VENDOR: PlaybookDocument = {
  ref: 'org:playbook/vendor-due-diligence@2',
  kind: 'playbook',
  name: 'vendor-due-diligence',
  version: 2,
  meta: 'baton:meta/playbook@1',
  title: 'Vendor due diligence',
  description: 'Check a vendor before a contract: who they are, what they promise, and what the team decides.',
  item_type: 'research',
  inputs: [{name: 'vendor', label: 'Vendor', value_kind: 'text', required: true}],
  start: 'profile',
  steps: [
    {key: 'profile', name: 'Profile the vendor', performer: {capability: 'research'}, results: [{kind: 'finding', min: 1}], transitions: [{on: 'done', to: 'terms'}]},
    {key: 'terms', name: 'Read the terms', performer: {capability: 'review'}, checks: [{kind: 'peer_review', on: 'finding', min: 1}], transitions: [{on: 'done', to: 'decide'}, {on: 'changes_requested', to: 'profile'}]},
    {key: 'decide', name: 'Decide with the lead', performer: {role: 'requester'}, approvals: [{count: 1, role: 'lead'}], transitions: [{on: 'approved', to: 'end'}]},
  ],
};

export const PLAYBOOKS: PlaybookDocument[] = [...BUILT_IN, VENDOR];

const namespaceOf = (document: {ref: string}) => (document.ref.startsWith('org:') ? 'org' : 'baton') as 'org' | 'baton';

export function summaryOf(document: PlaybookDocument): PlaybookSummary {
  const capabilities = [...new Set(document.steps.map((step) => step.performer?.capability).filter((one): one is string => !!one))].sort();
  return {ref: document.ref, namespace: namespaceOf(document), name: document.name, version: document.version, title: document.title, description: document.description, item_type: document.item_type, project: null, steps: document.steps.length, capabilities};
}

/** A withdrawal an admin made since the last reset: the version that fixes it and the reason, by its version's ref. */
export interface Withdrawal {
  readonly fixedBy: string;
  readonly reason: string;
  readonly by: Person;
  readonly at: string;
}

/**
 * What the Work types scenarios changed since the last reset: the types whose admin's publish met a version someone
 * else published meanwhile (definition-stale), and the versions withdrawn (definition-withdrawable).
 */
export const definitionChanges = {meanwhile: new Set<string>(), withdrawn: new Map<string, Withdrawal>()};

export function resetDefinitionChanges(): void {
  definitionChanges.meanwhile.clear();
  definitionChanges.withdrawn.clear();
}

/** A version as listSchemaVersions answers it once withdrawn: when, by which version, and why. */
export function withWithdrawal(version: SchemaVersion): SchemaVersion {
  const withdrawal = definitionChanges.withdrawn.get(version.ref);
  if (!withdrawal) return version;
  return {...version, withdrawn_at: withdrawal.at, withdrawn_by: withdrawal.fixedBy, withdraw_reason: {text: withdrawal.reason, author: ref(withdrawal.by)}} as SchemaVersion;
}

/**
 * The versions of one definition, newest first: one for the built-in ones, two for Vendor due diligence. `published`
 * names who published an Acme version and when, where the scenario says so.
 */
export function versionsOf(kind: 'item-type' | 'playbook', name: string, document: {ref: string; title: string; version: number}, published?: {at: string; by: Person}): SchemaVersion[] {
  const base = {namespace: namespaceOf(document), kind, name, title: document.title, digest: '3e91c0b4'.padEnd(64, '0'), meta: `baton:meta/${kind}@1`};
  if (kind === 'playbook' && name === 'vendor-due-diligence') {
    return [
      {...base, ref: document.ref, version: 2, published_at: '2026-12-20T09:12:00Z', published_by: ref('omar')},
      {
        ...base,
        ref: 'org:playbook/vendor-due-diligence@1',
        version: 1,
        published_at: '2026-12-12T15:30:00Z',
        published_by: ref('omar'),
        withdrawn_at: '2026-12-20T09:12:00Z',
        withdrawn_by: document.ref,
        withdraw_reason: {text: 'Step 2 asked for a legal review the vendor team does not do.', author: ref('omar')},
      },
    ] as SchemaVersion[];
  }
  const own = base.namespace === 'org';
  const at = published?.at ?? (own ? '2026-12-18T10:05:00Z' : '2026-11-02T09:00:00Z');
  return [{...base, ref: document.ref, version: document.version, published_at: at, published_by: own ? ref(published?.by ?? 'omar') : null}] as SchemaVersion[];
}
