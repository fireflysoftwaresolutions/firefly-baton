import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import type {ItemType, Me} from 'baton-ui';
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

/** Answers every open request by its path; an unknown one with an empty page. Runs rounds until the page settles. */
async function serve(fixture: ComponentFixture<unknown>, replies: Record<string, unknown>): Promise<void> {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const reply = replies[request.request.url];
      request.flush((reply ?? {items: [], next_cursor: null, total: 0}) as object);
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function signIn(who: Me): Promise<void> {
  TestBed.configureTestingModule({providers: consoleProviders()});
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

