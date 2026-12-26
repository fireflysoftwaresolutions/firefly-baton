import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {vi} from 'vitest';
import {type TestRequest} from '@angular/common/http/testing';
import {Toasts, type ItemType, type Me} from 'baton-ui';
import {visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {OPEN_STEP_UP_WINDOW, STEP_UP_CHANNEL} from '../../core/step-up';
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

/** The sign-in windows the page opened. */
let opened: string[] = [];

async function signIn(who: Me): Promise<void> {
  opened = [];
  // Any address the page goes to after publishing; the sign-in window as a test double.
  TestBed.configureTestingModule({providers: [...consoleProviders([{path: '**', children: []}]), {provide: OPEN_STEP_UP_WINDOW, useValue: (url: string) => (opened.push(url), {} as Window)}]});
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
    expect(visibleText(element.querySelector('h1'))).toBe('Publish a playbook for Market study');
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

  it('lines the Check’s contents up with its heading and its actions, on the card’s own padding', async () => {
    const fixture = await openResearch();
    const check = (fixture.nativeElement as HTMLElement).querySelector('.editor-check') as HTMLElement;
    const left = (selector: string) => check.querySelector(selector)!.getBoundingClientRect().left;
    expect(left('#check-state')).toBeCloseTo(left('#check-t'), 0);
    expect(left('#changes')).toBeCloseTo(left('#check-t'), 0);
    expect(left('footer .btn')).toBeCloseTo(left('#check-t'), 0);
  });

  it('starts every line of the unchanged-document sentence at one left edge when it wraps', async () => {
    const fixture = await openResearch();
    const host = fixture.nativeElement as HTMLElement;
    host.style.display = 'block';
    host.style.width = '390px';
    const line = host.querySelector('#changes li.quiet')!;
    const range = document.createRange();
    range.selectNodeContents(line);
    const lefts = [...new Set([...range.getClientRects()].map((rect) => Math.round(rect.left)))];
    expect([...range.getClientRects()].length).toBeGreaterThan(1);
    expect(lefts).toHaveLength(1);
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
    expect(visibleText(dialogOf(fixture).querySelector('h1'))).toBe('Publish Vendor due diligence for Market study?');
    expect(visibleText(dialogOf(fixture))).toContain('Members of Market study can start it from their agents');
    const publish = await writeReason(fixture, 'Our studies check each vendor before a contract.');
    publish.click();
    const [post] = http().match((request) => request.method === 'POST' && request.url === '/v1/schemas/playbook/vendor-due-diligence/versions');
    expect(post.request.body).toEqual({document: JSON.parse(documentField(fixture).value), project: 'prj_market', reason: 'Our studies check each vendor before a contract.'});
    post.flush({ref: 'org:playbook/vendor-due-diligence@3', namespace: 'org', kind: 'playbook', name: 'vendor-due-diligence', version: 3, title: 'Vendor due diligence', digest: 'd', published_at: '2026-12-21T09:42:05Z'});
    await fixture.whenStable();
    expect(TestBed.inject(Toasts).message()?.text).toBe('Published Vendor due diligence for Market study. Its members can start it now.');
  });
});

/** Acme's document playbook: its review step asks for the peer review of the document version its type requires. */
const studyDoc = {
  ref: 'org:playbook/market-study-doc@1',
  kind: 'playbook',
  name: 'market-study-doc',
  version: 1,
  meta: 'baton:meta/playbook@1',
  title: 'Market study document',
  description: 'Draft, review and publish a market study.',
  item_type: 'document',
  start: 'draft',
  steps: [
    {key: 'draft', name: 'Draft a section', performer: {capability: 'writing'}, transitions: [{to: 'developmental-review'}]},
    {
      key: 'developmental-review',
      name: 'Developmental review',
      performer: {capability: 'review'},
      checks: [{kind: 'peer_review', on: 'document_version', min: 1}],
      exit_criteria: [{type: 'checks_passed'}],
      transitions: [{to: 'publish'}],
    },
    {key: 'publish', name: 'Publish', performer: {role: 'maintainer'}, transitions: []},
  ],
};
/** The same playbook with the peer review taken out of its review step. */
const withoutReview = editableText({...studyDoc, steps: studyDoc.steps.map((step) => (step.key === 'developmental-review' ? {...step, checks: [], exit_criteria: []} : step))});
/** baton's answer to it (publishSchemaVersion, 422): one error per check the template requires that no step asks for. */
const dropsReview = {
  type: 'https://baton.firefly.dev/problems/validation',
  title: 'Validation failed',
  status: 422,
  slug: 'validation',
  detail: 'A playbook can add requirements, never remove them.',
  errors: [
    {
      pointer: '/document/steps',
      message: 'the document template requires a peer_review check on document_version: no step asks for it',
      required_check: {item_type: 'document', kind: 'peer_review', on: 'document_version'},
    },
  ],
};

describe('A playbook that drops its type’s requirement (AC-275)', () => {
  it('names the problem as Lea types it, at the step that no longer asks for the check, and offers no publishing', async () => {
    await signIn({...me('member'), principal: {...me('member').principal, recent_sign_in_until: '2026-12-21T09:55:00Z'}});
    await (async () => {
      const loaded = TestBed.inject(Projects).load();
      answer('/v1/projects', {items: [project('acme/market-study-eu', 'Market study', {id: 'prj_market'})], next_cursor: null});
      await loaded;
    })();
    const fixture = open({kind: 'playbook', namespace: 'org', name: 'market-study-doc'});
    const playbookValid = {...valid, schema: 'baton:meta/playbook@1'};
    const documentType = {...research, key: 'document', name: 'Document', prefix: 'DOC', template: 'baton:item-type/document@1', required_checks: [{kind: 'peer_review', on: 'document_version', min: 1}]};
    await serve(fixture, {
      '/v1/playbooks/org/market-study-doc': {summary: {ref: studyDoc.ref, name: 'market-study-doc', title: 'Market study document', version: 1, project: 'prj_market'}, digest: 'd', document: studyDoc},
      '/v1/item-types/document': documentType,
      '/v1/schemas:validate': playbookValid,
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('#check-state'))).toBe('Valid against baton:meta/playbook@1.');
    await typeAndCheck(fixture, withoutReview, playbookValid);
    const line = withoutReview.split('\n').findIndex((one) => one.includes('"checks": []')) + 1;
    expect([...element.querySelectorAll('#doc-problems button')].map((one) => visibleText(one))).toEqual([
      `Line ${line}, steps › 2 › checks: Developmental review no longer asks for the peer review of the document version that the document type requires. A playbook can add requirements, never remove them.`,
    ]);
    expect(visibleText(element.querySelector('#check-state'))).toBe('1 problem. Fix it to publish.');
    expect(reviewButton(fixture).disabled).toBe(true);
    expect(visibleText(element.querySelector('.editor-check footer'))).toContain('Fix 1 problem to publish.');
    expect(http().match((request) => request.method === 'POST' && request.url.endsWith('/versions'))).toEqual([]);
  });

  it('names the refusal at the step that no longer asks for the check, holds back publishing and keeps the reason', async () => {
    await signIn(fresh());
    const fixture = open({kind: 'playbook', namespace: 'org', name: 'market-study-doc'});
    const playbookValid = {...valid, schema: 'baton:meta/playbook@1'};
    await serve(fixture, {
      '/v1/playbooks/org/market-study-doc': {summary: {ref: studyDoc.ref, name: 'market-study-doc', title: 'Market study document', version: 1, project: null}, digest: 'd', document: studyDoc},
      '/v1/schemas:validate': playbookValid,
    });
    await typeAndCheck(fixture, withoutReview, playbookValid);
    reviewButton(fixture).click();
    await fixture.whenStable();
    (await writeReason(fixture, 'Our editors review each study after publishing.')).click();
    const [post] = http().match((request) => request.method === 'POST' && request.url === '/v1/schemas/playbook/market-study-doc/versions');
    post.flush(dropsReview, {status: 422, statusText: 'Unprocessable Content'});
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    const line = withoutReview.split('\n').findIndex((one) => one.includes('"checks": []')) + 1;
    const problem = element.querySelector('#doc-problems button') as HTMLButtonElement;
    expect(visibleText(problem)).toBe(
      `Line ${line}, steps › 2 › checks: Developmental review no longer asks for the peer review of the document version that the document type requires. A playbook can add requirements, never remove them.`,
    );
    expect(visibleText(element.querySelector('#check-state'))).toBe('1 problem. Fix it to publish.');
    expect(dialogOf(fixture).open).toBe(false);
    expect(reviewButton(fixture).disabled).toBe(true);
    expect(visibleText(element.querySelector('.editor-check footer'))).toContain('Fix 1 problem to publish.');
    expect(TestBed.inject(Toasts).message()).toBeNull();
    expect(document.activeElement).toBe(problem);
    problem.click();
    expect(documentField(fixture).selectionStart).toBe(withoutReview.indexOf('[]', withoutReview.indexOf('"checks": []')));
    // Put back, it is offered again, and the review opens with the reason she wrote.
    await typeAndCheck(fixture, editableText(studyDoc).replace('Draft, review', 'Draft, review twice'), playbookValid);
    reviewButton(fixture).click();
    await fixture.whenStable();
    expect((dialogOf(fixture).querySelector('textarea') as HTMLTextAreaElement).value).toBe('Our editors review each study after publishing.');
  });
});

/** Omar signed in at 09:02, 40 minutes ago: his admin actions need a fresh sign-in. */
const old = (role: 'admin' | 'member' = 'admin'): Me => ({...me(role), principal: {...me(role).principal, signed_in_at: '2026-12-21T09:02:00Z'}});

/** The sign-in window comes back: the console reads who the reader is again, now signed in at 09:43. */
async function signedInAgain(fixture: ComponentFixture<unknown>, role: 'admin' | 'member' = 'admin'): Promise<void> {
  const channel = new BroadcastChannel(STEP_UP_CHANNEL);
  channel.postMessage('done');
  channel.close();
  await new Promise((resolve) => setTimeout(resolve, 50));
  answer('/v1/me', {...me(role), principal: {...me(role).principal, signed_in_at: '2026-12-21T09:43:00Z', admin_until: '2026-12-21T09:58:00Z', recent_sign_in_until: '2026-12-21T09:58:00Z'}});
  await fixture.whenStable();
  await new Promise((resolve) => setTimeout(resolve));
  await fixture.whenStable();
}

describe('Publishing needs a fresh sign-in (AC-273)', () => {
  it('asks an admin to sign in again, keeps his document and reason, checks it again and publishes only when he confirms', async () => {
    const fixture = await openResearch(old());
    await typeAndCheck(fixture, edited('choice'), valid);
    reviewButton(fixture).click();
    await fixture.whenStable();
    (await writeReason(fixture, 'Leads asked to see the countries a study covers.')).click();
    await fixture.whenStable();
    const dialog = dialogOf(fixture);
    const panel = dialog.querySelector('.step-up') as HTMLElement;
    expect(visibleText(panel.querySelector('h2'))).toBe('Sign in again to confirm it is you');
    expect(visibleText(panel)).toContain('baton asks for this before changes to Acme’s definitions, which every new item and run follows.');
    expect(visibleText(panel)).toContain('Your document and reason are kept, and you come back here.');
    expect(http().match((request) => request.method === 'PATCH')).toEqual([]);
    (panel.querySelector('button.primary') as HTMLButtonElement).click();
    expect(opened).toEqual(['/auth/login?step_up=true&return_to=%2Fstep-up-done']);
    await signedInAgain(fixture);
    // The check runs again on the kept document before he can publish.
    const [again] = validations();
    expect(again.request.body.instance.fields).toEqual([researchDoc.fields[0], countries]);
    again.flush(valid);
    await fixture.whenStable();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector('.step-up')).toBeNull();
    expect(visibleText(dialog.querySelector('.notice'))).toMatch(/^Signed in again at .+\. Your document and reason are kept; check them and publish when ready\.$/);
    expect((dialog.querySelector('textarea') as HTMLTextAreaElement).value).toBe('Leads asked to see the countries a study covers.');
    expect(documentField(fixture).value).toBe(edited('choice'));
    expect(http().match((request) => request.method === 'PATCH')).toEqual([]);
    (dialog.querySelector('button[type=submit]') as HTMLButtonElement).click();
    expect(http().match((request) => request.method === 'PATCH')).toHaveLength(1);
  });

  it('shows the same panel when baton refuses an old sign-in, and publishes nothing', async () => {
    const fixture = await openResearch();
    await typeAndCheck(fixture, edited('choice'), valid);
    reviewButton(fixture).click();
    await fixture.whenStable();
    (await writeReason(fixture, 'Leads asked to see the countries a study covers.')).click();
    const [patch] = http().match((request) => request.method === 'PATCH');
    patch.flush({type: 'https://baton.firefly.dev/problems/recent-sign-in-required', title: 'recent sign-in required', status: 403, slug: 'recent-sign-in-required'}, {status: 403, statusText: 'Forbidden'});
    await fixture.whenStable();
    expect(visibleText(dialogOf(fixture).querySelector('.step-up h2'))).toBe('Sign in again to confirm it is you');
    expect(TestBed.inject(Toasts).message()).toBeNull();
  });

  it('asks a maintainer to sign in again before she publishes her project’s playbook', async () => {
    await signIn(old('member'));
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
    (await writeReason(fixture, 'Our studies check each vendor before a contract.')).click();
    await fixture.whenStable();
    expect(visibleText(dialogOf(fixture).querySelector('.step-up'))).toContain('baton asks for this before changes to Market study’s playbooks, which every new run in it follows.');
    expect(http().match((request) => request.method === 'POST' && request.url.endsWith('/versions'))).toEqual([]);
  });
});

describe('A publish baton refuses', () => {
  /** Opens Research, edits it, and publishes version 2 with a reason; baton answers with the problem `slug`. */
  async function refused(slug: string, status: number): Promise<ComponentFixture<DefinitionEditor>> {
    const fixture = await openResearch();
    await typeAndCheck(fixture, edited('choice'), valid);
    reviewButton(fixture).click();
    await fixture.whenStable();
    (await writeReason(fixture, 'Leads asked to see the countries a study covers.')).click();
    const [patch] = http().match((request) => request.method === 'PATCH');
    patch.flush({type: `https://baton.firefly.dev/problems/${slug}`, title: slug, status, slug}, {status, statusText: slug});
    await fixture.whenStable();
    return fixture;
  }

  for (const [slug, status] of [['not-found', 404], ['forbidden', 403]] as const) {
    it(`says which version was not published and how to keep the work when baton answers ${slug}`, async () => {
      const fixture = await refused(slug, status);
      const dialog = dialogOf(fixture);
      expect(dialog.open).toBe(true);
      expect(visibleText(dialog.querySelector('[role=alert]'))).toBe(
        'Version 2 of Research was not published: baton no longer finds Research, or you can no longer change it. Your document and reason are kept; copy the document, then reload Work types.',
      );
      expect((dialog.querySelector('textarea') as HTMLTextAreaElement).value).toBe('Leads asked to see the countries a study covers.');
      expect(documentField(fixture).value).toBe(edited('choice'));
    });
  }

  it('says baton’s own sentence for any other refusal', async () => {
    const fixture = await refused('item-locked', 409);
    expect(visibleText(dialogOf(fixture).querySelector('[role=alert]'))).toBe('Someone holds the lock on this item; you can still comment.');
  });
});

describe('Someone published meanwhile (AC-273)', () => {
  it('keeps the edits, names the version to compare with, and publishes them as the next one', async () => {
    const fixture = await openResearch();
    await typeAndCheck(fixture, edited('choice'), valid);
    reviewButton(fixture).click();
    await fixture.whenStable();
    (await writeReason(fixture, 'Leads asked to see the countries a study covers.')).click();
    const [patch] = http().match((request) => request.method === 'PATCH');
    patch.flush({type: 'https://baton.firefly.dev/problems/stale-version', title: 'stale version', status: 409, slug: 'stale-version'}, {status: 409, statusText: 'Conflict'});
    const second = {ref: 'org:item-type/research@2', namespace: 'org', kind: 'item-type', name: 'research', version: 2, title: 'Research', digest: 'd', published_at: '2026-12-21T09:31:00Z', published_by: {id: 'mbr_omar', display_name: 'Omar Haddad'}};
    const secondDoc = {...researchDoc, ref: second.ref, version: 2, built_in: false, done_when: [...researchDoc.done_when, 'Every source is dated.']};
    await serve(fixture, {'/v1/schemas/item-type/research/versions': {items: [second, {...second, ref: researchDoc.ref, namespace: 'baton', version: 1}], next_cursor: null}});
    const element = fixture.nativeElement as HTMLElement;
    expect(dialogOf(fixture).open).toBe(false);
    expect(visibleText(element.querySelector('bt-banner.stale'))).toMatch(/Omar Haddad published version 2 at .+ while you were editing\. Your edits are kept below; check them against version 2, then publish them as version 3\./);
    expect(documentField(fixture).value).toBe(edited('choice'));
    expect(reviewButton(fixture).disabled).toBe(true);
    // One version on the page: the banner's version 3 is the one the heading, the button and the context name.
    expect(visibleText(element.querySelector('h1'))).toBe('Publish version 3 of Research');
    expect(visibleText(reviewButton(fixture))).toBe('Review version 3…');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Checked against baton:meta/item-type@1; starts from version 1, version 2 is newer');
    (element.querySelector('bt-banner.stale button') as HTMLButtonElement).click();
    await serve(fixture, {'/v1/schemas/item-type/research/versions/2': {...second, document: secondDoc, meta: 'baton:meta/item-type@1'}, '/v1/schemas:validate': valid, '/v1/items': {items: [], next_cursor: null, total: 0}});
    expect(visibleText(element.querySelector('h1'))).toBe('Publish version 3 of Research');
    expect([...element.querySelectorAll('#changes li')].map((one) => visibleText(one))).toEqual(['Adds the field Countries (choice of 5, required).', 'Removes the done-when criterion “Every source is dated.”.', 'Done also needs 1 approval by a maintainer.']);
    expect(element.querySelector('bt-banner.stale')).toBeNull();
    reviewButton(fixture).click();
    await fixture.whenStable();
    (await writeReason(fixture, 'Leads asked to see the countries a study covers.')).click();
    const [again] = http().match((request) => request.method === 'PATCH');
    expect(again.request.body.base_version).toBe(2);
  });
});
