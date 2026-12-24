import type {ItemType, PlaybookSummary, SchemaVersion} from 'baton-ui';
import {doneNeeds, fromWords, noRegistryMatch, playbooksContext, playbooksInOrder, playbookSteps, refParts, registryContext, registryFrom, typeFacts, typesContext, typesInOrder, versionRows} from './definitions-model';

const type = (key: string, overrides: Partial<ItemType> = {}): ItemType =>
  ({
    key,
    name: key.charAt(0).toUpperCase() + key.slice(1),
    prefix: key.slice(0, 2).toUpperCase(),
    built_in: true,
    hidden: false,
    template: `baton:item-type/${key}@1`,
    fields: [],
    sections: [],
    required_checks: [],
    required_approvals: [],
    result_kinds: [],
    procedure: 'baton:playbook/single-step@1',
    version: 1,
    ...overrides,
  }) as ItemType;
const playbook = (name: string, namespace: 'baton' | 'org', version = 1): PlaybookSummary =>
  ({ref: `${namespace}:playbook/${name}@${version}`, namespace, name, version, title: name, description: '', item_type: 'research', steps: 4, capabilities: []}) as PlaybookSummary;
const now = new Date('2026-12-21T09:42:05Z');
const zone = 'Europe/Madrid';

describe('definitions model', () => {
  it('counts the kinds of work, built in and the organization’s own', () => {
    const brief = type('market-brief', {name: 'Market brief', built_in: false, template: 'org:item-type/market-brief@3', version: 3});
    expect(typesContext([type('research'), type('task'), brief], 'Acme')).toBe('3 kinds of work: 2 built in and 1 of Acme’s');
    expect(typesContext([type('research'), type('task')], 'Acme')).toBe('Acme uses the 2 built-in kinds of work');
    expect(playbooksContext([playbook('market-research', 'baton'), playbook('vendor-due-diligence', 'org', 2)], 'Acme')).toBe('2 playbooks: 1 built in and 1 of Acme’s');
  });

  it('orders playbooks the organization’s own first, then by the kind they serve, non-code first, and those for any work last', () => {
    const serving = (name: string, title: string, item_type: string | null, capabilities: string[] = [], namespace: 'baton' | 'org' = 'baton') => ({...playbook(name, namespace), title, item_type, capabilities});
    const listed = [
      serving('code-change', 'Code change', null, ['code', 'review']),
      serving('data-analysis', 'Data analysis', 'analysis', ['data', 'review', 'writing']),
      serving('document-analysis', 'Document analysis', 'analysis', ['research', 'writing']),
      serving('document-generation', 'Document generation with review', 'document', ['review', 'writing']),
      serving('market-research', 'Market and desk research', 'research', ['research', 'review', 'writing']),
      serving('single-step', 'Single-step procedure', null),
      serving('vendor-due-diligence', 'Vendor due diligence', 'research', ['research', 'review'], 'org'),
    ];
    expect(playbooksInOrder(listed).map((one) => one.title)).toEqual([
      'Vendor due diligence',
      'Market and desk research',
      'Document generation with review',
      'Data analysis',
      'Document analysis',
      'Single-step procedure',
      'Code change',
    ]);
  });

  it('orders the kinds of work the organization’s own first, then the built-in ones non-code first, as the playbooks are', () => {
    // The registry answers in key order, which put Bug second.
    const byKey = ['analysis', 'bug', 'data', 'decision', 'deliverable', 'document', 'feature', 'research', 'review', 'spike', 'task'].map((key) => type(key));
    const brief = type('market-brief', {name: 'Market brief', built_in: false, template: 'org:item-type/market-brief@3', version: 3});
    expect(typesInOrder([...byKey, brief]).map((one) => one.key)).toEqual([
      'market-brief',
      'research',
      'document',
      'review',
      'decision',
      'deliverable',
      'analysis',
      'data',
      'task',
      'feature',
      'bug',
      'spike',
    ]);
  });

  it('says what done needs from the template’s checks and approvals, or its criteria when it asks for none', () => {
    expect(doneNeeds(type('research', {required_checks: [{kind: 'fact_check', on: 'finding', min: 1}]}))).toBe('A fact check of each finding');
    expect(doneNeeds(type('document', {required_checks: [{kind: 'peer_review', on: 'document_version', min: 1}], required_approvals: [{count: 1, role: 'maintainer'}]}))).toBe(
      'A peer review of each document version and 1 approval by a maintainer',
    );
    expect(doneNeeds(type('task'))).toBe('Its done-when criteria');
  });

  it('names where a definition comes from: built in, or the organization’s with its version, and hidden ones', () => {
    expect(fromWords(type('research'), 'Acme')).toBe('Built in');
    expect(fromWords(type('market-brief', {built_in: false, version: 3}), 'Acme')).toBe('Acme, version 3');
    expect(fromWords(type('spike', {hidden: true}), 'Acme')).toBe('Built in, hidden');
    expect(refParts('org:playbook/vendor-due-diligence@2')).toEqual({namespace: 'org', kind: 'playbook', name: 'vendor-due-diligence', version: 2});
    expect(refParts('not a ref')).toBeNull();
  });

  it('lists what a type asks for in the template’s order, the procedure named by its playbook', () => {
    const research = type('research', {
      fields: [{name: 'due', label: 'Due', value_kind: 'date', required: false}],
      sections: [
        {name: 'question', label: 'Question', required: true},
        {name: 'scope', label: 'Scope', required: false},
      ],
      required_checks: [{kind: 'fact_check', on: 'finding', min: 1}],
      result_kinds: ['finding', 'report'],
    } as Partial<ItemType>);
    expect(typeFacts(research, {description: 'Answer a question from sources (R41.3).', doneWhen: ['Every finding has a citation.']}, 'Single step')).toEqual([
      {label: 'For', value: 'Answer a question from sources.'},
      {label: 'Done needs', value: 'A fact check of each finding'},
      {label: 'Done when', value: 'Every finding has a citation.'},
      {label: 'Fields', value: 'Due, a date'},
      {label: 'Sections', value: 'Question (required), Scope'},
      {label: 'Results', value: 'finding, report'},
      {label: 'Procedure', value: 'Single step'},
    ]);
  });

  it('reads a playbook’s steps in order: who does each, what closes it and where each outcome leads', () => {
    const document = {
      steps: [
        {key: 'frame', name: 'Frame the question', performer: {role: 'requester'}, approvals: [{count: 1, role: 'maintainer'}], transitions: [{on: 'done', to: 'collect'}]},
        {key: 'collect', name: 'Collect sources', performer: {capability: 'research'}, optional: true, results: [{kind: 'finding', min: 1}], transitions: [{on: 'done', to: 'check'}]},
        {key: 'check', name: 'Fact check', performer: {capability: 'review'}, checks: [{kind: 'fact_check', on: 'finding', min: 1}], transitions: [{on: 'done', to: 'end'}, {on: 'changes_requested', to: 'collect'}]},
      ],
    };
    expect(playbookSteps(document)).toEqual([
      {number: 1, name: 'Frame the question', who: 'The requester', optional: false, closes: '1 approval by a maintainer', next: 'Done, then 2. Collect sources'},
      {number: 2, name: 'Collect sources', who: 'Someone who does research, optional', optional: true, closes: 'At least 1 finding', next: 'Done, then 3. Fact check'},
      {number: 3, name: 'Fact check', who: 'Someone who reviews', optional: false, closes: 'A fact check of each finding', next: 'Done ends the run · Changes requested, back to 2. Collect sources'},
    ]);
    expect(playbookSteps({})).toEqual([]);
  });

  it('lists versions newest first: the current one, and a withdrawn one with its fix and its reason quoted with who withdrew it', () => {
    const version = (number: number, overrides: Partial<SchemaVersion> = {}) =>
      ({ref: `org:playbook/vendor-due-diligence@${number}`, namespace: 'org', kind: 'playbook', name: 'vendor-due-diligence', version: number, title: 'Vendor due diligence', digest: 'd', published_at: '2026-12-20T09:00:00Z', published_by: {id: 'mbr_omar', display_name: 'Omar Haddad'}, ...overrides}) as SchemaVersion;
    const rows = versionRows(
      [version(2), version(1, {published_at: '2026-12-12T09:00:00Z', withdrawn_at: '2026-12-20T10:00:00Z', withdrawn_by: 'org:playbook/vendor-due-diligence@2', withdraw_reason: {text: 'Step 4 asked for a legal review.', author: {id: 'mbr_omar', display_name: 'Omar Haddad'}}})],
      2,
      now,
      zone,
    );
    expect(rows).toEqual([
      {version: 2, label: 'Version 2', state: 'current', line: 'Omar Haddad, Dec 20'},
      {version: 1, label: 'Version 1', state: 'withdrawn', line: 'Fixed by version 2 on Dec 20: “Step 4 asked for a legal review.” Omar Haddad'},
    ]);
    expect(versionRows([version(1, {namespace: 'baton', published_by: null})], 1, now, zone)[0].line).toBe('baton, Dec 20');
  });

  it('says an organization with no document of its own uses the built-in ones, one per document whatever versions are listed', () => {
    const doc = (ref: string, version: number, extra: Partial<SchemaVersion> = {}) => ({ref, namespace: ref.split(':')[0], kind: 'item-type', name: ref.split('/')[1].split('@')[0], version, title: 't', digest: 'd', published_at: '2026-11-02T09:00:00Z', ...extra}) as SchemaVersion;
    expect(registryContext([doc('baton:item-type/research@1', 1), doc('baton:item-type/task@2', 2), doc('baton:item-type/task@1', 1)], 'Acme')).toBe('Acme uses the 2 built-in definitions');
    // A project playbook comes from its project, by name, or from a project the reader cannot name.
    const project = doc('org:playbook/eu-review@1', 1, {kind: 'playbook', project: 'prj_01jfb0q4z6x8n2m4k6h8g0f2d4'});
    expect(registryFrom(project, 'Acme', () => 'EU fee launch')).toBe('EU fee launch');
    expect(registryFrom(project, 'Acme', () => null)).toBe('A project');
  });

  it('says what the Registry’s filters left out in plain words, keeping an acronym as it is', () => {
    expect(noRegistryMatch('mcp-tool', 'baton', 'Acme')).toBe('No MCP tool built in');
    expect(noRegistryMatch('result-kind', null, 'Acme')).toBe('No result kind');
    expect(noRegistryMatch(null, 'org', 'Acme')).toBe('Nothing from Acme');
  });
});
