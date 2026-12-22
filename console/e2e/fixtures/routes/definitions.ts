// The Types and playbooks pages for the fixture world, read only: one item type (getItemType), the playbooks and one
// playbook with its document (listPlaybooks, getPlaybook), and the versions of a definition (listSchemaVersions).
// The item types list and a template's document are answered by create-item.ts. Every other request falls through.
import type {RouteModule} from '../server.ts';
import {PLAYBOOKS, summaryOf, versionsOf} from '../worlds/definitions.ts';
import {DOCUMENTS, typeOf} from './create-item.ts';

const definitions: RouteModule = ({path, method, url, json, problem, scenario}) => {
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
