import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {vi} from 'vitest';
import {type TestRequest} from '@angular/common/http/testing';
import {Toasts, type ItemType, type Me} from 'baton-ui';
import {visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {editableText} from './editor-model';
import {DefinitionEditor} from './editor';

const researchDoc = {
  ref: 'baton:item-type/research@1',
  kind: 'item-type',
  name: 'research',
  version: 1,
  meta: 'baton:meta/item-type@1',
  title: 'Research',
  description: 'Answer a question from sources.',
  key: 'research',
  prefix: 'RS',
  built_in: true,
  fields: [{name: 'due', label: 'Due', value_kind: 'date', required: false}],
  sections: [{name: 'question', label: 'Question', required: true}],
  done_when: ['Every finding has at least one citation.'],
  required_checks: [{kind: 'fact_check', on: 'finding', min: 1}],
  required_approvals: [],
  result_kinds: ['finding', 'report'],
  procedure: 'baton:playbook/single-step@1',
};
const taskDoc = {...researchDoc, ref: 'baton:item-type/task@1', name: 'task', title: 'Task', description: 'A piece of work.', key: 'task', prefix: 'T', fields: [], required_checks: []};
const research = {key: 'research', name: 'Research', prefix: 'RS', built_in: true, hidden: false, template: 'baton:item-type/research@1', fields: [], sections: [], required_checks: [], required_approvals: [], result_kinds: [], procedure: 'baton:playbook/single-step@1', version: 1} as ItemType;
const task = {...research, key: 'task', name: 'Task', prefix: 'T', template: 'baton:item-type/task@1'} as ItemType;
const vendorDoc = {
  ref: 'org:playbook/vendor-due-diligence@2',
  kind: 'playbook',
  name: 'vendor-due-diligence',
  version: 2,
  meta: 'baton:meta/playbook@1',
  title: 'Vendor due diligence',
  description: 'Check a vendor before a contract.',
  item_type: 'research',
  steps: [{key: 'profile', name: 'Profile the vendor', performer: {capability: 'research'}, transitions: []}],
};

/** Every request the page sent, with its query, in order. */
let seen: string[] = [];
beforeEach(() => (seen = []));

/** Answers every open request by its path; an unknown one with an empty page. Runs rounds until the page settles. */
async function serve(fixture: ComponentFixture<unknown>, replies: Record<string, unknown>): Promise<void> {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      seen.push(request.request.urlWithParams);
      const reply = replies[request.request.url];
      request.flush((reply ?? {items: [], next_cursor: null, total: 0}) as object);
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function signIn(who: Me): Promise<void> {
  // Any address the page goes to after publishing.
  TestBed.configureTestingModule({providers: consoleProviders([{path: '**', children: []}])});
  const signedIn = TestBed.inject(ConsoleSession).load();
  answer('/v1/me', who);
  await signedIn;
}

function open(inputs: Record<string, string>): ComponentFixture<DefinitionEditor> {
  const fixture = TestBed.createComponent(DefinitionEditor);
  for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
  return fixture;
}

const documentField = (fixture: ComponentFixture<unknown>) => (fixture.nativeElement as HTMLElement).querySelector('textarea#doc') as HTMLTextAreaElement;

describe('The definition editor opens', () => {
  it('on Publish a new version, prefilled from the current version, for the next one', async () => {
    await signIn(me('admin'));
    const fixture = open({kind: 'type', key: 'research'});
    await serve(fixture, {'/v1/item-types/research': research, '/v1/schemas/item-type/research/versions/1': {ref: researchDoc.ref, document: researchDoc, meta: 'baton:meta/item-type@1'}});
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('h1'))).toBe('Publish version 2 of Research');
    expect(visibleText(element.querySelector('.page-head .context'))).toContain('baton:meta/item-type@1');
    expect(documentField(fixture).value).toBe(editableText(researchDoc));
    expect(documentField(fixture).getAttribute('spellcheck')).toBe('false');
  });

  it('on Add a type, with its name, key and prefix in the template it starts from', async () => {
    await signIn(me('admin'));
    const fixture = open({kind: 'new-type', name: 'Market brief', key: 'market-brief', prefix: 'MB'});
    await serve(fixture, {'/v1/item-types': [research, task], '/v1/schemas/item-type/task/versions/1': {ref: taskDoc.ref, document: taskDoc, meta: 'baton:meta/item-type@1'}});
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('h1'))).toBe('Add the type Market brief');
    expect((element.querySelector('#start-from') as HTMLSelectElement).value).toBe('task');
    const document = JSON.parse(documentField(fixture).value);
    expect([document.name, document.key, document.prefix, document.title]).toEqual(['market-brief', 'market-brief', 'MB', 'Market brief']);
    expect(document.fields).toEqual([]);
  });

  it('on Publish a playbook for a project, starting from a playbook', async () => {
    await signIn(me('member'));
    const loaded = TestBed.inject(Projects).load();
    answer('/v1/projects', {items: [project('acme/market-study-eu', 'Market study', {id: 'prj_market'})], next_cursor: null});
    await loaded;
    const fixture = open({kind: 'new-playbook', project: 'prj_market'});
    await serve(fixture, {
      '/v1/playbooks': {items: [{ref: vendorDoc.ref, namespace: 'org', name: 'vendor-due-diligence', version: 2, title: 'Vendor due diligence', item_type: 'research', steps: 1}], next_cursor: null},
      '/v1/playbooks/org/vendor-due-diligence': {summary: {ref: vendorDoc.ref}, digest: 'd', document: vendorDoc},
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('h1'))).toBe('Publish a playbook for market-study-eu');
    expect(JSON.parse(documentField(fixture).value).steps).toEqual(vendorDoc.steps);
  });
});

const countries = {name: 'countries', label: 'Countries', value_kind: 'choice', required: true, choices: ['de', 'fr', 'es', 'it', 'nl']};
/** Research with the field Countries of the value kind given, and an approval by a maintainer. */
const edited = (kind: string) => editableText({...researchDoc, fields: [...researchDoc.fields, {...countries, value_kind: kind}], required_approvals: [{count: 1, role: 'maintainer'}]});
const valid = {valid: true, schema: 'baton:meta/item-type@1', errors: []};
/** An admin signed in within 15 minutes. */
const fresh = (): Me => ({...me('admin'), principal: {...me('admin').principal, admin_until: '2026-12-21T09:55:00Z'}});
const validations = () => http().match((request) => request.url === '/v1/schemas:validate');
const reviewButton = (fixture: ComponentFixture<unknown>) => (fixture.nativeElement as HTMLElement).querySelector('.editor-check footer .btn.primary') as HTMLButtonElement;
const dialogOf = (fixture: ComponentFixture<unknown>) => (fixture.nativeElement as HTMLElement).querySelector('bt-reason-dialog dialog') as HTMLDialogElement;

/** Types the document, lets 600 ms pass and answers the check with `answer`. */
async function typeAndCheck(fixture: ComponentFixture<unknown>, text: string, answer: object): Promise<TestRequest> {
  vi.useFakeTimers({toFake: ['setTimeout', 'clearTimeout']});
  try {
    const field = documentField(fixture);
    field.value = text;
    field.dispatchEvent(new Event('input', {bubbles: true}));
    vi.advanceTimersByTime(599);
    expect(validations()).toEqual([]);
    vi.advanceTimersByTime(1);
  } finally {
    vi.useRealTimers();
  }
  const [request] = validations();
  request.flush(answer);
  await fixture.whenStable();
  return request;
}

async function openResearch(who: Me = fresh()): Promise<ComponentFixture<DefinitionEditor>> {
  await signIn(who);
  const fixture = open({kind: 'type', key: 'research'});
  await serve(fixture, {
    '/v1/item-types/research': research,
    '/v1/schemas/item-type/research/versions/1': {ref: researchDoc.ref, document: researchDoc, meta: 'baton:meta/item-type@1'},
    '/v1/schemas:validate': valid,
    '/v1/items': {items: [{id: 'RS-ii8vx2k4m9pq'}], next_cursor: null, total: 1},
  });
  return fixture;
}

async function writeReason(fixture: ComponentFixture<unknown>, reason: string): Promise<HTMLButtonElement> {
  const dialog = dialogOf(fixture);
  const field = dialog.querySelector('textarea') as HTMLTextAreaElement;
  field.value = reason;
  field.dispatchEvent(new Event('input', {bubbles: true}));
  await fixture.whenStable();
  return dialog.querySelector('button[type=submit]') as HTMLButtonElement;
}

describe('The checked editor (AC-272)', () => {
  it('names each problem by line and place 600 ms after the last key, moves the caret there, and offers no publishing', async () => {
    const fixture = await openResearch();
    const request = await typeAndCheck(fixture, edited('choise'), {valid: false, schema: 'baton:meta/item-type@1', errors: [{pointer: '/fields/1/value_kind', message: "'choise' is not one of ['text', 'choice']"}]});
    expect(request.request.body.schema).toBe('baton:meta/item-type@1');
    expect(request.request.body.instance).toMatchObject({ref: 'org:item-type/research@2', version: 2, fields: [researchDoc.fields[0], {...countries, value_kind: 'choise'}]});
    const element = fixture.nativeElement as HTMLElement;
    const text = edited('choise');
    const line = text.split('\n').findIndex((one) => one.includes('"choise"')) + 1;
    expect(visibleText(element.querySelector('#check-state'))).toBe('1 problem. Fix it to publish.');
    const problem = element.querySelector('#doc-problems button') as HTMLButtonElement;
    expect(visibleText(problem)).toBe(`Line ${line}, fields › 2 › value_kind: use one of text or choice.`);
    expect(reviewButton(fixture).disabled).toBe(true);
    expect(visibleText(element.querySelector('.editor-check footer'))).toContain('Fix 1 problem to publish.');
    problem.click();
    expect(documentField(fixture).selectionStart).toBe(text.indexOf('"choise"'));
    expect(document.activeElement).toBe(documentField(fixture));
  });

  it('says it is valid, what changes and who it affects, and publishes only when confirmed with a reason', async () => {
    const fixture = await openResearch();
    await typeAndCheck(fixture, edited('choice'), valid);
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('#check-state'))).toBe('Valid against baton:meta/item-type@1.');
    expect([...element.querySelectorAll('#changes li')].map((one) => visibleText(one))).toEqual(['Adds the field Countries (choice of 5, required).', 'Done also needs 1 approval by a maintainer.']);
    expect(visibleText(element.querySelector('#who'))).toBe('The 1 research item in Acme stays on version 1 until someone moves it with a reason.');
    expect(seen).toContain('/v1/items?template=baton:item-type/research@1&limit=3');
    reviewButton(fixture).click();
    await fixture.whenStable();
    const dialog = dialogOf(fixture);
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1'))).toBe('Publish version 2 of Research?');
    expect([...dialog.querySelectorAll('.consequences li')].map((one) => visibleText(one))).toEqual([
      'New research items use version 2 from now on: Adds the field Countries (choice of 5, required). Done also needs 1 approval by a maintainer.',
      'The 1 research item in Acme stays on version 1 until someone moves it with a reason.',
      'Version 1 never changes and stays readable. A published version cannot be edited; a wrong one is withdrawn by a fixed one.',
    ]);
    expect((await writeReason(fixture, 'Too short')).disabled).toBe(true);
    const publish = await writeReason(fixture, 'Leads asked to see the countries a study covers.');
    expect(visibleText(publish)).toBe('Publish version 2');
    expect(http().match((request) => request.method === 'PATCH')).toEqual([]);
    publish.click();
    const [patch] = http().match((request) => request.method === 'PATCH');
    expect(patch.request.url).toBe('/v1/item-types/research');
    expect(patch.request.body).toEqual({template: JSON.parse(edited('choice')), base_version: 1, reason: 'Leads asked to see the countries a study covers.'});
    patch.flush({...research, version: 2, template: 'org:item-type/research@2'});
    await fixture.whenStable();
    expect(TestBed.inject(Toasts).message()?.text).toBe('Published version 2 of Research. New research items use it.');
  });

  it('says when the document is the same as the version it starts from, and offers no publishing', async () => {
    const fixture = await openResearch();
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('#changes'))).toBe('This document is the same as version 1. Change something to publish a new version.');
    expect(reviewButton(fixture).disabled).toBe(true);
  });

  it('keeps the fallback sentence when the count cannot load', async () => {
    await signIn(fresh());
    const fixture = open({kind: 'type', key: 'research'});
    await serve(fixture, {'/v1/item-types/research': research, '/v1/schemas/item-type/research/versions/1': {ref: researchDoc.ref, document: researchDoc, meta: 'baton:meta/item-type@1'}, '/v1/schemas:validate': valid, '/v1/items': {items: [], next_cursor: null}});
    expect(visibleText((fixture.nativeElement as HTMLElement).querySelector('#who'))).toBe('Research items keep the version they were created with until someone moves them with a reason.');
  });

  it('adds a new type with its key and prefix once confirmed with a reason', async () => {
    await signIn(fresh());
    const fixture = open({kind: 'new-type', name: 'Market brief', key: 'market-brief', prefix: 'MB'});
    await serve(fixture, {'/v1/item-types': [research, task], '/v1/schemas/item-type/task/versions/1': {ref: taskDoc.ref, document: taskDoc, meta: 'baton:meta/item-type@1'}, '/v1/schemas:validate': valid});
    reviewButton(fixture).click();
    await fixture.whenStable();
    const dialog = dialogOf(fixture);
    expect(visibleText(dialog.querySelector('h1'))).toBe('Add the type Market brief (MB)?');
    expect(visibleText(dialog.querySelector('.consequences'))).toBe('Items get ids like MB-ii8w2k4m9pqa. The prefix never changes once you add it.');
    const add = await writeReason(fixture, 'Leads write a market brief before each study.');
    expect(visibleText(add)).toBe('Add type');
    add.click();
    const [post] = http().match((request) => request.method === 'POST' && request.url === '/v1/item-types');
    expect(post.request.body).toEqual({key: 'market-brief', name: 'Market brief', prefix: 'MB', template: JSON.parse(documentField(fixture).value), reason: 'Leads write a market brief before each study.'});
    post.flush({...task, key: 'market-brief', name: 'Market brief', prefix: 'MB'});
    await fixture.whenStable();
    expect(TestBed.inject(Toasts).message()?.text).toBe('Added Market brief. New items can use it now.');
  });

  it('publishes a maintainer’s playbook in her project', async () => {
    await signIn({...me('member'), principal: {...me('member').principal, recent_sign_in_until: '2026-12-21T09:55:00Z'}});
    const loaded = TestBed.inject(Projects).load();
    answer('/v1/projects', {items: [project('acme/market-study-eu', 'Market study', {id: 'prj_market'})], next_cursor: null});
    await loaded;
    const fixture = open({kind: 'new-playbook', project: 'prj_market'});
    await serve(fixture, {
      '/v1/playbooks': {items: [{ref: vendorDoc.ref, namespace: 'org', name: 'vendor-due-diligence', version: 2, title: 'Vendor due diligence', item_type: 'research', steps: 1}], next_cursor: null},
      '/v1/playbooks/org/vendor-due-diligence': {summary: {ref: vendorDoc.ref}, digest: 'd', document: vendorDoc},
      '/v1/schemas:validate': {...valid, schema: 'baton:meta/playbook@1'},
    });
    reviewButton(fixture).click();
    await fixture.whenStable();
    expect(visibleText(dialogOf(fixture).querySelector('h1'))).toBe('Publish Vendor due diligence for market-study-eu?');
    const publish = await writeReason(fixture, 'Our studies check each vendor before a contract.');
    publish.click();
    const [post] = http().match((request) => request.method === 'POST' && request.url === '/v1/schemas/playbook/vendor-due-diligence/versions');
    expect(post.request.body).toEqual({document: JSON.parse(documentField(fixture).value), project: 'prj_market', reason: 'Our studies check each vendor before a contract.'});
  });
});
