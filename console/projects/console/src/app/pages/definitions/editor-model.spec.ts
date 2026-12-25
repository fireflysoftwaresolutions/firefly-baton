import type {ItemType} from 'baton-ui';
import {changesOf, checkProblems, droppedChecks, editableText, itemsStay, keyFrom, prefixCheck, readDocument, refusedProblems, runsStay, withdrawItems, withdrawRuns} from './editor-model';

const research = {
  ref: 'baton:item-type/research@1',
  kind: 'item-type',
  name: 'research',
  version: 1,
  meta: 'baton:meta/item-type@1',
  title: 'Research',
  description: 'Answer a question from sources, with findings that cite them.',
  key: 'research',
  prefix: 'RS',
  built_in: true,
  fields: [{name: 'due', label: 'Due', value_kind: 'date', required: false}],
  sections: [{name: 'question', label: 'Question', required: true}],
  done_when: ['Every finding has at least one citation.'],
  required_checks: [{kind: 'fact_check', on: 'finding', min: 1}],
  required_approvals: [] as unknown[],
  result_kinds: ['finding', 'report'],
  procedure: 'baton:playbook/single-step@1',
};
const countries = {name: 'countries', label: 'Countries', value_kind: 'choice', required: true, choices: ['de', 'fr', 'es', 'it', 'nl']};

describe('The editor’s document', () => {
  it('starts from the version without the parts baton fills in for the next one', () => {
    const text = editableText(research);
    expect(JSON.parse(text)).not.toHaveProperty('ref');
    expect(JSON.parse(text)).not.toHaveProperty('version');
    expect(JSON.parse(text)).not.toHaveProperty('built_in');
    expect(JSON.parse(text).fields).toEqual(research.fields);
    expect(text.split('\n')[1]).toBe('  "kind": "item-type",');
  });

  it('names the line of a JSON mistake', () => {
    const text = '{\n  "title": "Research",\n  "fields": [\n    {"name": "due",}\n  ]\n}';
    const read = readDocument(text);
    expect('problem' in read && read.problem.text).toMatch(/^Line 4: /);
  });

  it('refuses a document over 64 KB with its size', () => {
    const read = readDocument(JSON.stringify({description: 'x'.repeat(71 * 1024)}));
    expect('problem' in read && read.problem.text).toBe('The document is 71 KB; the most is 64 KB.');
  });
});

describe('The check’s problems', () => {
  const edited = {...research, fields: [research.fields[0], {...countries, value_kind: 'choise'}]};
  const text = editableText(edited);
  const valueKindLine = text.split('\n').findIndex((line) => line.includes('"choise"')) + 1;

  it('names the line and the place of a value outside the allowed ones, with the allowed ones (AC-272)', () => {
    const problems = checkProblems(text, [{pointer: '/fields/1/value_kind', message: "'choise' is not one of ['text', 'long_text', 'number', 'date', 'choice', 'member', 'uri', 'boolean']"}]);
    expect(problems.map((one) => one.text)).toEqual([`Line ${valueKindLine}, fields › 2 › value_kind: use one of text, long_text, number, date, choice, member, uri or boolean.`]);
    expect(text.slice(problems[0].offset, problems[0].offset + 8)).toBe('"choise"');
  });

  it('keeps the precise problem when the object around it fails for the same reason', () => {
    const problems = checkProblems(text, [
      {pointer: '/fields/1', message: "{'required': ['choices']} should not be valid under {...}"},
      {pointer: '/fields/1/value_kind', message: "'choise' is not one of ['text', 'choice']"},
    ]);
    expect(problems.map((one) => one.text)).toEqual([`Line ${valueKindLine}, fields › 2 › value_kind: use one of text or choice.`]);
  });

  it('places a missing property on the object that lacks it', () => {
    const text = editableText({...research, fields: [{name: 'due', value_kind: 'date', required: false}]});
    const objectLine = text.split('\n').findIndex((line) => line.includes('"name": "due"')) ;
    const [problem] = checkProblems(text, [{pointer: '/fields/0/label', message: 'required'}]);
    expect(problem.text).toBe(`Line ${objectLine}, fields › 1 › label: add it; it is required.`);
  });
});

describe('A publication baton refused (AC-275)', () => {
  const review = {key: 'review', name: 'Review', checks: [{kind: 'fact_check', on: 'finding', min: 1}]};
  const before = {title: 'Vendor due diligence', item_type: 'research', steps: [{key: 'profile', name: 'Profile the vendor'}, review]};
  const factCheck = {item_type: 'research', kind: 'fact_check', on: 'finding'};
  const dropped = {pointer: '/document/steps', message: 'the research template requires a fact_check check on finding: no step asks for it', required_check: factCheck};

  it('places a dropped check at the steps by its fields, when the step that asked for it is gone', () => {
    const text = editableText({...before, steps: [before.steps[0]]});
    const [problem] = refusedProblems(text, before, [{...dropped, message: 'Refused: a required check is missing.'}]);
    expect(problem.text).toBe(`Line ${text.split('\n').findIndex((line) => line.includes('"steps"')) + 1}, steps: No step asks for the fact check of the finding that the research type requires. A playbook can add requirements, never remove them.`);
    expect(text.slice(problem.offset, problem.offset + 1)).toBe('[');
  });

  it('places a dropped check by its fields at the step that asked for it, whatever words its message has', () => {
    const text = editableText({...before, steps: [before.steps[0], {...review, checks: []}]});
    const [problem] = refusedProblems(text, before, [{...dropped, message: 'La plantilla de research exige un fact_check sobre finding.'}]);
    const checksLine = text.split('\n').findIndex((line) => line.includes('"checks"')) + 1;
    expect(problem.text).toBe(`Line ${checksLine}, steps › 2 › checks: Review no longer asks for the fact check of the finding that the research type requires. A playbook can add requirements, never remove them.`);
  });

  it('places any other error in the document as the check places its own', () => {
    const text = editableText({...before, steps: [{...before.steps[0], performer: {capability: 'vendor-review'}}, review]});
    const problems = refusedProblems(text, before, [{pointer: '/document/steps/0/performer/capability', message: 'no such capability: vendor-review'}]);
    expect(problems.map((one) => one.text)).toEqual([`Line ${text.split('\n').findIndex((line) => line.includes('"vendor-review"')) + 1}, steps › 1 › performer › capability: no such capability: vendor-review.`]);
  });

  it('finds the checks a playbook drops: on another result kind or below the minimum, never one on no result kind', () => {
    const required = [
      {kind: 'fact_check', on: 'finding', min: 2},
      {kind: 'peer_review', on: 'report', min: 1},
      {kind: 'legal_review', min: 1},
    ];
    const playbook = {...before, steps: [before.steps[0], {...review, checks: [{kind: 'fact_check', on: 'finding', min: 1}, {kind: 'peer_review', on: 'finding'}]}]};
    expect(droppedChecks(playbook, required)).toEqual([
      {pointer: '/document/steps', message: 'the research template requires a fact_check check on finding: no step asks for it', required_check: factCheck},
      {pointer: '/document/steps', message: 'the research template requires a peer_review check on report: no step asks for it', required_check: {item_type: 'research', kind: 'peer_review', on: 'report'}},
    ]);
    const kept = {...playbook, steps: [before.steps[0], {...review, checks: [{kind: 'fact_check', on: 'finding', min: 3}, {kind: 'peer_review', on: 'report'}]}]};
    expect(droppedChecks(kept, required)).toEqual([]);
  });

  it('finds no problem in the document when baton refused something else', () => {
    expect(refusedProblems(editableText(before), before, [{pointer: '/reason', message: 'too short'}])).toEqual([]);
  });
});

describe('What changes', () => {
  it('says a required choice field is added and that done needs an approval (AC-272)', () => {
    const after = {...research, fields: [...research.fields, countries], required_approvals: [{count: 1, role: 'maintainer'}]};
    expect(changesOf('item-type', research, after)).toEqual(['Adds the field Countries (choice of 5, required).', 'Done also needs 1 approval by a maintainer.']);
  });

  it('names a renamed, a removed and a newly required part', () => {
    const before = {...research, fields: [...research.fields, countries], sections: [...research.sections, {name: 'scope', label: 'Scope', required: false}]};
    const after = {
      ...research,
      fields: [{...countries, name: 'markets'}],
      sections: [{name: 'question', label: 'Question', required: true}, {name: 'scope', label: 'Scope', required: true}],
      required_checks: [],
      result_kinds: ['finding', 'report', 'dataset'],
    };
    expect(changesOf('item-type', before, after)).toEqual([
      'Removes the field Due.',
      'Renames the field Countries from countries to markets.',
      'Makes the section Scope required.',
      'Done no longer needs a fact check of each finding.',
      'Adds the result kind dataset.',
    ]);
  });

  it('lists nothing when only the order of the keys changed', () => {
    const reordered = Object.fromEntries(Object.entries(research).reverse());
    expect(changesOf('item-type', research, reordered)).toEqual([]);
  });

  it('says a change it has no words for in general', () => {
    expect(changesOf('item-type', research, {...research, procedure: 'org:playbook/vendor-due-diligence@2'})).toEqual(['Changes the procedure to org:playbook/vendor-due-diligence@2.']);
    expect(changesOf('item-type', research, {...research, extra: {a: 1}})).toEqual(['Changes other parts of the document.']);
  });

  it('says which steps of a playbook are added, removed, moved or done by someone else', () => {
    const step = (key: string, name: string, performer: object) => ({key, name, performer, transitions: []});
    const before = {title: 'Vendor due diligence', steps: [step('profile', 'Profile the vendor', {capability: 'research'}), step('terms', 'Read the terms', {capability: 'review'}), step('decide', 'Decide', {role: 'requester'})]};
    const after = {title: 'Vendor due diligence', steps: [step('terms', 'Read the terms', {role: 'maintainer'}), step('profile', 'Profile the vendor', {capability: 'research'}), step('legal', 'Legal reading', {capability: 'review'})]};
    expect(changesOf('playbook', before, after)).toEqual(['Adds the step Legal reading.', 'Removes the step Decide.', 'Moves the step Read the terms to place 1.', 'Read the terms is now done by a maintainer.']);
  });
});

describe('Add a type', () => {
  const types = [{key: 'research', name: 'Research', prefix: 'RS'}] as ItemType[];

  it('fills the key from the name', () => {
    expect(keyFrom('Market brief')).toBe('market-brief');
    expect(keyFrom('  Étude de marché (EU) ')).toBe('etude-de-marche-eu');
    expect(keyFrom('2026 review')).toBe('review');
  });

  it('checks the prefix as it is typed', () => {
    expect(prefixCheck('MB', types)).toEqual({ok: true, text: 'MB is free.'});
    expect(prefixCheck('RS', types)).toEqual({ok: false, text: 'RS is already Research’s prefix.'});
    expect(prefixCheck('P', types)).toEqual({ok: false, text: 'P is reserved for plans; pick another.'});
    expect(prefixCheck('NFR', types)).toEqual({ok: false, text: 'NFR is reserved for non-functional requirements; pick another.'});
    expect(prefixCheck('mb', types)).toEqual({ok: false, text: 'Use 1 to 3 capital letters, such as MB.'});
    expect(prefixCheck('', types).ok).toBe(false);
  });
});

describe('Who it affects', () => {
  it('counts the items that stay on the version, with a sentence while the count is unknown', () => {
    expect(itemsStay(1, 'Research', 1, 'Acme')).toBe('The 1 research item in Acme stays on version 1 until someone moves it with a reason.');
    expect(itemsStay(4, 'Market brief', 3, 'Acme')).toBe('The 4 market brief items in Acme stay on version 3 until someone moves them with a reason.');
    expect(itemsStay(0, 'Research', 1, 'Acme')).toBe('No research item uses version 1 yet.');
    expect(itemsStay(null, 'Research', 1, 'Acme')).toBe('Research items keep the version they were created with until someone moves them with a reason.');
  });

  it('counts the runs that stay on the version', () => {
    expect(runsStay(2, 1)).toBe('2 runs follow version 1 and stay on it.');
    expect(runsStay(1, 1)).toBe('1 run follows version 1 and stays on it.');
    expect(runsStay(0, 1)).toBe('No run follows version 1.');
    expect(runsStay(null, 1)).toBe('Running runs stay on the version they started with.');
  });

  it('names the items a withdrawal leaves valid, up to three (AC-274)', () => {
    expect(withdrawItems(['MB-5', 'MB-6'], 2, 2)).toBe('MB-5 and MB-6, written under version 2, stay valid and readable under it.');
    expect(withdrawItems(['MB-1', 'MB-2', 'MB-3'], 12, 2)).toBe('MB-1, MB-2, MB-3 and 9 more, written under version 2, stay valid and readable under it.');
    expect(withdrawItems(['MB-5'], 1, 2)).toBe('MB-5, written under version 2, stays valid and readable under it.');
    expect(withdrawItems([], 0, 2)).toBe('No item was written under version 2.');
    expect(withdrawItems([], null, 2)).toBe('Items written under version 2 stay valid and readable under it.');
  });

  it('counts the runs a playbook withdrawal leaves running', () => {
    expect(withdrawRuns(2, 2, 3)).toBe('2 runs follow version 2 and keep running on it. New runs start on version 3.');
    expect(withdrawRuns(0, 2, 3)).toBe('No run follows version 2. New runs start on version 3.');
    expect(withdrawRuns(null, 2, 3)).toBe('Runs that follow version 2 keep running on it. New runs start on version 3.');
  });
});

