import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {Router} from '@angular/router';
import {page} from 'vitest/browser';
import {type TestRequest} from '@angular/common/http/testing';
import {Toasts, type ItemType, type Playbook, type PlaybookSummary, type SchemaVersion} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {DefinitionPage} from './definition';
import {DefinitionsPage} from './definitions';

const research = {
  key: 'research',
  name: 'Research',
  prefix: 'RS',
  built_in: true,
  hidden: false,
  template: 'baton:item-type/research@1',
  fields: [{name: 'due', label: 'Due', value_kind: 'date', required: false}],
  sections: [{name: 'question', label: 'Question', required: true}],
  required_checks: [{kind: 'fact_check', on: 'finding', min: 1}],
  required_approvals: [],
  result_kinds: ['finding', 'report'],
  procedure: 'baton:playbook/single-step@1',
  version: 1,
} as ItemType;
const brief = {...research, key: 'market-brief', name: 'Market brief', prefix: 'MB', built_in: false, template: 'org:item-type/market-brief@3', required_checks: [], required_approvals: [{count: 1, role: 'lead'}], version: 3} as ItemType;
const summary = (name: string, namespace: 'baton' | 'org', version: number, title: string): PlaybookSummary =>
  ({ref: `${namespace}:playbook/${name}@${version}`, namespace, name, version, title, description: '', item_type: 'research', steps: 3, capabilities: ['research']}) as PlaybookSummary;
const vendor: Playbook = {
  summary: summary('vendor-due-diligence', 'org', 2, 'Vendor due diligence'),
  digest: 'd',
  document: {
    description: 'Check a vendor before a contract.',
    steps: [
      {key: 'profile', name: 'Profile the vendor', performer: {capability: 'research'}, results: [{kind: 'finding', min: 1}], transitions: [{on: 'done', to: 'decide'}]},
      {key: 'decide', name: 'Decide with the lead', performer: {role: 'requester'}, optional: true, approvals: [{count: 1, role: 'lead'}], transitions: [{on: 'approved', to: 'end'}, {on: 'changes_requested', to: 'profile'}]},
    ],
  },
};
const version = (ref: string, number: number, extra: Partial<SchemaVersion> = {}): SchemaVersion =>
  ({ref, namespace: ref.split(':')[0], kind: 'playbook', name: 'n', version: number, title: 't', digest: 'd', published_at: '2026-12-20T09:12:00Z', published_by: {id: 'mbr_omar', display_name: 'Omar Haddad'}, ...extra}) as SchemaVersion;

async function serve(fixture: ComponentFixture<unknown>, replies: Record<string, unknown>): Promise<void> {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const reply = replies[request.request.url];
      if (reply === 404) request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
      else request.flush((reply ?? {items: [], next_cursor: null}) as object);
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function signIn(role: 'admin' | 'member'): Promise<void> {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me(role));
  await signedIn;
}

const lists = {'/v1/item-types': [brief, research], '/v1/playbooks': {items: [summary('market-research', 'baton', 1, 'Market and desk research'), vendor.summary], next_cursor: null}};

/** The page's actions: its buttons and button links, by their words. */
const actions = (element: HTMLElement) => [...element.querySelectorAll('.page-actions .btn, .defs-actions .btn, .def-actions .btn')].map((one) => visibleText(one as HTMLElement));

/** Types into a field as a person does: the value, then the input event. */
function typeInto(field: HTMLInputElement | HTMLTextAreaElement | null, value: string): void {
  field!.value = value;
  field!.dispatchEvent(new Event('input', {bubbles: true}));
}

async function withProjects(...projects: ReturnType<typeof project>[]): Promise<void> {
  const loaded = TestBed.inject(Projects).load();
  answer('/v1/projects', {items: projects, next_cursor: null});
  await loaded;
}

describe('Acting on Work types (AC-271)', () => {
  it('offers an admin Add a type and no project playbook', async () => {
    await signIn('admin');
    await withProjects(project('acme/market-study-eu', 'Market study', {id: 'prj_market'}));
    const fixture = TestBed.createComponent(DefinitionsPage);
    await serve(fixture, lists);
    expect(actions(fixture.nativeElement as HTMLElement)).toEqual(['Add a type…']);
  });

  for (const tab of ['types', 'playbooks', 'registry'] as const) {
    it(`draws each loading row of ${tab} with the cells of a loaded row, so no column moves when the list arrives`, async () => {
      await signIn('admin');
      await withProjects(project('acme/market-study-eu', 'Market study', {id: 'prj_market'}));
      const fixture = TestBed.createComponent(DefinitionsPage);
      fixture.componentRef.setInput('tab', tab);
      await fixture.whenStable();
      const element = fixture.nativeElement as HTMLElement;
      const loading = [...element.querySelectorAll('[btSkeleton] .row-item')].map((row) => row.querySelectorAll(':scope > .cell').length);
      await serve(fixture, {...lists, '/v1/schemas': {items: [version('org:playbook/vendor-due-diligence@2', 2)], next_cursor: null}});
      const columns = element.querySelectorAll('.card.list .row-head > span').length;
      expect(columns).toBeGreaterThan(3);
      expect(loading).toEqual([columns, columns, columns, columns]);
    });
  }

  it('offers a maintainer Publish a playbook for each project she maintains, by its name, and no action on the types', async () => {
    await signIn('member');
    await withProjects(project('acme/market-study-eu', 'Market study', {id: 'prj_market'}), project('acme/payments', 'Payments', {your_role: 'contributor'}));
    const fixture = TestBed.createComponent(DefinitionsPage);
    await serve(fixture, lists);
    const element = fixture.nativeElement as HTMLElement;
    expect(actions(element)).toEqual(['Publish a playbook for Market study…']);
    expect(element.querySelector('.defs-actions a.btn')?.getAttribute('href')).toBe('/org/work-types/playbooks/new?project=prj_market');
    expect(element.querySelector('dialog')).toBeNull();
  });

  it('fills a new type’s key from its name and checks the prefix as it is typed', async () => {
    TestBed.configureTestingModule({providers: consoleProviders([{path: 'org/work-types/new', children: []}])});
    const signedIn = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', me('admin'));
    await signedIn;
    const fixture = TestBed.createComponent(DefinitionsPage);
    await serve(fixture, lists);
    const element = fixture.nativeElement as HTMLElement;
    (element.querySelector('.defs-actions button') as HTMLButtonElement).click();
    await fixture.whenStable();
    const dialog = element.querySelector('dialog.add-type') as HTMLDialogElement;
    expect(dialog.open).toBe(true);
    typeInto(dialog.querySelector('#type-name'), 'Field study');
    await fixture.whenStable();
    expect((dialog.querySelector('#type-key') as HTMLInputElement).value).toBe('field-study');
    const go = dialog.querySelector('button[type=submit]') as HTMLButtonElement;
    typeInto(dialog.querySelector('#type-prefix'), 'RS');
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('#type-prefix-check'))).toBe('RS is already Research’s prefix.');
    expect(go.disabled).toBe(true);
    typeInto(dialog.querySelector('#type-prefix'), 'P');
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('#type-prefix-check'))).toBe('P is reserved for plans; pick another.');
    typeInto(dialog.querySelector('#type-prefix'), 'FS');
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('#type-prefix-check'))).toBe('FS is free.');
    expect(go.disabled).toBe(false);
    go.click();
    await fixture.whenStable();
    expect(TestBed.inject(Router).url).toBe('/org/work-types/new?name=Field%20study&key=field-study&prefix=FS');
  });

  it('draws Add a type’s fields as the console’s fields, with the danger border on a key or prefix it refuses', async () => {
    TestBed.configureTestingModule({providers: consoleProviders([{path: 'org/work-types/new', children: []}])});
    const signedIn = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', me('admin'));
    await signedIn;
    const fixture = TestBed.createComponent(DefinitionsPage);
    await serve(fixture, lists);
    const element = fixture.nativeElement as HTMLElement;
    (element.querySelector('.defs-actions button') as HTMLButtonElement).click();
    await fixture.whenStable();
    const [name, key, prefix] = ['#type-name', '#type-key', '#type-prefix'].map((id) => element.querySelector(`dialog.add-type ${id}`) as HTMLInputElement);
    // The field style: the control height (32 px at 1440) and 12 px inside, as every other form's text field.
    expect([name, key, prefix].map((field) => [getComputedStyle(field).minHeight, getComputedStyle(field).paddingLeft])).toEqual([
      ['32px', '12px'],
      ['32px', '12px'],
      ['32px', '12px'],
    ]);
    const border = (field: HTMLInputElement) => getComputedStyle(field).borderTopColor;
    // Nothing typed yet is nothing refused.
    expect([key.getAttribute('aria-invalid'), prefix.getAttribute('aria-invalid')]).toEqual(['false', 'false']);
    typeInto(name, 'Field study');
    typeInto(key, 'research');
    typeInto(prefix, 'RS');
    await fixture.whenStable();
    expect([key.getAttribute('aria-invalid'), prefix.getAttribute('aria-invalid')]).toEqual(['true', 'true']);
    expect([border(key), border(prefix)]).toEqual([border(prefix), border(key)]);
    expect(border(prefix)).not.toBe(border(name));
    typeInto(key, 'field-study');
    typeInto(prefix, 'FS');
    await fixture.whenStable();
    expect([key.getAttribute('aria-invalid'), prefix.getAttribute('aria-invalid')]).toEqual(['false', 'false']);
    expect([border(key), border(prefix)]).toEqual([border(name), border(name)]);
  });

  it('offers a member no publishing on a type’s page', async () => {
    await signIn('member');
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'type');
    fixture.componentRef.setInput('key', 'research');
    await serve(fixture, {'/v1/item-types/research': research, '/v1/playbooks/baton/single-step': {summary: summary('single-step', 'baton', 1, 'One step'), digest: 'd', document: {}}});
    expect(visibleText((fixture.nativeElement as HTMLElement).querySelector('h1'))).toBe('Research');
    expect(actions(fixture.nativeElement as HTMLElement)).toEqual([]);
  });

  it('offers an admin Publish a new version of a type', async () => {
    const typePage = {
      '/v1/item-types/research': research,
      '/v1/schemas/item-type/research/versions': {items: [version('baton:item-type/research@1', 1, {namespace: 'baton', published_by: null})], next_cursor: null},
      '/v1/playbooks/baton/single-step': {summary: summary('single-step', 'baton', 1, 'One step'), digest: 'd', document: {}},
    };
    await signIn('admin');
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'type');
    fixture.componentRef.setInput('key', 'research');
    await serve(fixture, typePage);
    const element = fixture.nativeElement as HTMLElement;
    expect(actions(element)).toEqual(['Publish a new version…']);
    expect(element.querySelector('.def-actions a.btn')?.getAttribute('href')).toBe('/org/work-types/research/publish');
  });

  it('offers a project playbook’s maintainer Publish a new version, and none to a contributor', async () => {
    const page = {'/v1/playbooks/org/vendor-due-diligence': {...vendor, summary: {...vendor.summary, project: 'prj_market'}}, '/v1/item-types/research': research};
    await signIn('member');
    await withProjects(project('acme/market-study-eu', 'Market study', {id: 'prj_market'}));
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'playbook');
    fixture.componentRef.setInput('namespace', 'org');
    fixture.componentRef.setInput('name', 'vendor-due-diligence');
    await serve(fixture, page);
    const element = fixture.nativeElement as HTMLElement;
    expect(actions(element)).toEqual(['Publish a new version…']);
    expect(element.querySelector('.def-actions a.btn')?.getAttribute('href')).toBe('/org/work-types/playbooks/org/vendor-due-diligence/publish');
  });

  it('offers a contributor of the playbook’s project nothing', async () => {
    await signIn('member');
    await withProjects(project('acme/market-study-eu', 'Market study', {id: 'prj_market', your_role: 'contributor'}));
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'playbook');
    fixture.componentRef.setInput('namespace', 'org');
    fixture.componentRef.setInput('name', 'vendor-due-diligence');
    await serve(fixture, {'/v1/playbooks/org/vendor-due-diligence': {...vendor, summary: {...vendor.summary, project: 'prj_market'}}, '/v1/item-types/research': research});
    expect(actions(fixture.nativeElement as HTMLElement)).toEqual([]);
  });
});

describe('Types and playbooks', () => {
  // AC-271 (in part: the admins' and maintainers' actions): a member reads every type and has no action on it.
  it('lists the kinds of work with what done needs and where each comes from, read only for a member', async () => {
    await signIn('member');
    const fixture = TestBed.createComponent(DefinitionsPage);
    await serve(fixture, lists);
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 kinds of work: 1 built in and 1 of Acme’s');
    expect([...element.querySelectorAll('nav.tabs a')].map((link) => visibleText(link))).toEqual(['Work item types 2', 'Playbooks 2', 'Registry']);
    expect(visibleText(element.querySelector('bt-banner'))).toContain('Only Acme admins add types and publish templates and kinds. Maintainers publish playbooks for their projects.');
    const rows = [...element.querySelectorAll('.defs .row-item')].map((row) => [...row.querySelectorAll('.cell')].map((cell) => visibleText(cell)));
    expect(rows).toEqual([
      ['Market brief', 'MB', 'Version 3', '1 approval by a lead', 'Acme'],
      ['Research', 'RS', 'Version 1', 'A fact check of each finding', 'Built in'],
    ]);
    expect(element.querySelector('.defs a.row-link')?.getAttribute('href')).toBe('/org/work-types/market-brief');
    // No add, publish or withdraw action for a member.
    expect(actions(element)).toEqual([]);
    await expectNoAxeViolations(element);
  });

  it('lists the playbooks with the kind of work each serves, and shows an admin no banner', async () => {
    await signIn('admin');
    const fixture = TestBed.createComponent(DefinitionsPage);
    fixture.componentRef.setInput('tab', 'playbooks');
    await serve(fixture, lists);
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 playbooks: 1 built in and 1 of Acme’s');
    expect(element.querySelector('bt-banner')).toBeNull();
    const rows = [...element.querySelectorAll('.defs-pb .row-item')].map((row) => [...row.querySelectorAll('.cell')].map((cell) => visibleText(cell)));
    expect(rows).toEqual([
      ['Vendor due diligence', 'Research', '3 steps', 'Acme, version 2'],
      ['Market and desk research', 'Research', '3 steps', 'Built in'],
    ]);
    expect(element.querySelectorAll('.defs-pb a.row-link')[0].getAttribute('href')).toBe('/org/work-types/playbooks/org/vendor-due-diligence');
  });

  describe('the Registry tab', () => {
    const doc = (ref: string, kind: SchemaVersion['kind'], title: string, published_at: string, extra: Partial<SchemaVersion> = {}): SchemaVersion => {
      const [namespace, rest] = ref.split(':');
      const [name, number] = rest.split('/')[1].split('@');
      return {ref, namespace, kind, name, version: Number(number), title, digest: 'd'.repeat(64), published_at, published_by: null, ...extra} as SchemaVersion;
    };
    // listSchemas answers in its own order (kind, namespace, name): the page puts the definitions first.
    const latest = [
      doc('baton:handoff-package/handoff-package@1', 'handoff-package', 'Handoff package', '2026-11-02T09:00:00Z'),
      doc('baton:item-type/research@1', 'item-type', 'Research', '2026-11-02T09:00:00Z'),
      doc('org:item-type/market-brief@3', 'item-type', 'Market brief', '2026-12-20T09:12:00Z'),
      doc('baton:playbook/market-research@1', 'playbook', 'Market and desk research', '2026-11-02T09:00:00Z'),
      doc('baton:result-kind/finding@1', 'result-kind', 'Finding', '2026-11-02T09:00:00Z'),
    ];
    const withdrawn = doc('org:item-type/market-brief@2', 'item-type', 'Market brief', '2026-12-12T15:30:00Z', {withdrawn_at: '2026-12-20T09:12:00Z', withdrawn_by: 'org:item-type/market-brief@3'});

    async function openRegistry(asked: string[] = []) {
      await signIn('member');
      const fixture = TestBed.createComponent(DefinitionsPage);
      fixture.componentRef.setInput('tab', 'registry');
      const replyTo = async () => {
        for (let round = 0; round < 6; round++) {
          for (const request of http().match(() => true) as TestRequest[]) {
            const url = request.request.url;
            if (url === '/v1/schemas') {
              asked.push(request.request.urlWithParams);
              request.flush({items: request.request.params.get('latest') === 'false' ? [...latest, withdrawn] : latest, next_cursor: null});
            } else request.flush(((lists as Record<string, unknown>)[url] ?? {items: [], next_cursor: null}) as object);
          }
          await fixture.whenStable();
          await new Promise((resolve) => setTimeout(resolve));
        }
      };
      await replyTo();
      const element = fixture.nativeElement as HTMLElement;
      const rows = () => [...element.querySelectorAll('.defs-reg .row-item')].map((row) => [...row.querySelectorAll('.cell:not(.end)')].map((cell) => visibleText(cell)));
      return {fixture, element, rows, replyTo};
    }

    it('lists every document by its reference, kind, where it comes from and its version, the definitions first and Acme’s own first in each kind', async () => {
      const {element, rows} = await openRegistry();
      expect([...element.querySelectorAll('nav.tabs a')].map((link) => visibleText(link))).toEqual(['Work item types 2', 'Playbooks 2', 'Registry']);
      expect(element.querySelector('nav.tabs a[aria-current="page"]')?.getAttribute('href')).toBe('/org/work-types/registry');
      expect(visibleText(element.querySelector('.page-head .context'))).toBe('5 definitions: 4 built in and 1 of Acme’s');
      expect(rows()).toEqual([
        ['org:item-type/market-brief@3', 'Item type', 'Acme', 'Version 3, Dec 20'],
        ['baton:item-type/research@1', 'Item type', 'Built in', 'Version 1, Nov 2'],
        ['baton:playbook/market-research@1', 'Playbook', 'Built in', 'Version 1, Nov 2'],
        ['baton:result-kind/finding@1', 'Result kind', 'Built in', 'Version 1, Nov 2'],
        ['baton:handoff-package/handoff-package@1', 'Handoff package', 'Built in', 'Version 1, Nov 2'],
      ]);
      // Each reference to copy, as agents and the CLI name versions; baton's payload schemas change only with a release.
      expect(element.querySelector('.defs-reg .row-item button')?.getAttribute('aria-label')).toBe('Copy the reference org:item-type/market-brief@3');
      expect(visibleText(element.querySelector('.defs-reg footer'))).toBe('Payload schemas are built by baton from its contracts; they change only with a release.');
      // Read only: nothing to publish here.
      expect(element.querySelector('.btn.primary')).toBeNull();
      await expectNoAxeViolations(element);
    });

    it('labels each value of a row on a phone, Kind as well as From and Version', async () => {
      await page.viewport(390, 844);
      try {
        const {fixture, element} = await openRegistry();
        const row = element.querySelector('.defs-reg .row-item') as HTMLElement;
        const captions = [...row.querySelectorAll('.cell[data-label]')].map((cell) => getComputedStyle(cell, '::before').content);
        expect(captions).toEqual(['"Kind"', '"From"', '"Version"']);
        // A phone has no hover to read a cut value: a long reference wraps instead.
        (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:358px';
        await fixture.whenStable();
        const cut = [...element.querySelectorAll('.defs-reg .row-item .trunc')].filter((one) => one.scrollWidth > one.clientWidth + 1).map((one) => one.textContent?.trim());
        expect(cut).toEqual([]);
      } finally {
        await page.viewport(1440, 900);
      }
    });

    /** Answers every read but listSchemas, which the test answers itself, then lets the page settle. */
    async function settleAll(fixture: ComponentFixture<unknown>) {
      for (let round = 0; round < 4; round++) {
        for (const request of http().match((one) => one.url !== '/v1/schemas') as TestRequest[]) request.flush(((lists as Record<string, unknown>)[request.request.url] ?? {items: [], next_cursor: null}) as object);
        await fixture.whenStable();
        await new Promise((resolve) => setTimeout(resolve));
      }
    }
    const schemaReads = () => http().match((one) => one.url === '/v1/schemas') as TestRequest[];
    const unavailable = (request: TestRequest) => request.flush({type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 503}, {status: 503, statusText: 'Unavailable'});

    it('says the registry could not load, and its Retry reads the registry again, not the types and playbooks', async () => {
      await signIn('member');
      const fixture = TestBed.createComponent(DefinitionsPage);
      fixture.componentRef.setInput('tab', 'registry');
      await settleAll(fixture);
      schemaReads().forEach(unavailable);
      await settleAll(fixture);
      const element = fixture.nativeElement as HTMLElement;
      const banner = element.querySelector('bt-banner') as HTMLElement;
      expect(visibleText(banner.querySelector('.heading'))).toBe('baton could not load the registry');
      expect(visibleText(element.querySelector('.page-head .context'))).toBe('The registry could not load');
      expect(visibleText(banner)).toContain('Types and playbooks in use keep working.');
      (banner.querySelector('button') as HTMLButtonElement).click();
      await fixture.whenStable();
      const again = schemaReads();
      expect(again.map((one) => one.request.urlWithParams)).toEqual(['/v1/schemas?latest=true&limit=500']);
      again.forEach((one) => one.flush({items: latest, next_cursor: null}));
      await settleAll(fixture);
      expect(element.querySelectorAll('.defs-reg .row-item').length).toBe(5);
      expect(element.querySelector('bt-banner[tone="danger"]')).toBeNull();
    });

    it('says on its tab that the registry could not load, even when the types and playbooks failed too', async () => {
      await signIn('member');
      const fixture = TestBed.createComponent(DefinitionsPage);
      fixture.componentRef.setInput('tab', 'registry');
      for (let round = 0; round < 4; round++) {
        (http().match(() => true) as TestRequest[]).forEach(unavailable);
        await fixture.whenStable();
        await new Promise((resolve) => setTimeout(resolve));
      }
      const element = fixture.nativeElement as HTMLElement;
      expect(visibleText(element.querySelector('.page-head .context'))).toBe('The registry could not load');
      expect(visibleText(element.querySelector('bt-banner .heading'))).toBe('baton could not load the registry');
    });

    it('keeps the list and sets Only the latest version back when every version cannot load, and says so', async () => {
      const {fixture, element, rows} = await openRegistry();
      const only = () => [...element.querySelectorAll('label.check')].find((one) => visibleText(one) === 'Only the latest version')!.querySelector('input') as HTMLInputElement;
      only().click();
      // baton refuses before the page renders the click: the box must still go back.
      schemaReads().forEach(unavailable);
      await settleAll(fixture);
      expect(only().checked).toBe(true);
      expect(rows().length).toBe(5);
      expect(visibleText(element.querySelector('.reg-failed .heading'))).toBe('baton could not load every version');
      // The list it keeps is no longer busy.
      expect(element.querySelector('.defs-reg')?.getAttribute('aria-busy')).toBeNull();
    });

    it('takes only the last request’s answer: an older failure after latest, back and latest again changes nothing', async () => {
      const {fixture, element, rows} = await openRegistry();
      const only = () => [...element.querySelectorAll('label.check')].find((one) => visibleText(one) === 'Only the latest version')!.querySelector('input') as HTMLInputElement;
      for (let click = 0; click < 3; click++) {
        only().click();
        await fixture.whenStable();
      }
      const [first, back, last] = schemaReads();
      expect([first, back, last].map((one) => one.request.params.get('latest'))).toEqual(['false', 'true', 'false']);
      unavailable(first);
      await settleAll(fixture);
      // The old read's failure changes nothing: the later reads still load.
      expect(element.querySelector('.defs-reg')?.getAttribute('aria-busy')).toBe('true');
      back.flush({items: latest, next_cursor: null});
      last.flush({items: [...latest, withdrawn], next_cursor: null});
      await settleAll(fixture);
      expect(only().checked).toBe(false);
      expect(element.querySelector('.reg-failed')).toBeNull();
      expect(rows().map((row) => row[0])).toContain('org:item-type/market-brief@2');
      expect(element.querySelector('.defs-reg')?.getAttribute('aria-busy')).toBeNull();
    });

    it('sets the box back to the choice the shown list answers when the last of two reads fails', async () => {
      const {fixture, element, rows} = await openRegistry();
      const only = () => [...element.querySelectorAll('label.check')].find((one) => visibleText(one) === 'Only the latest version')!.querySelector('input') as HTMLInputElement;
      // Every version, then latest only again; the first answer is dropped as an earlier read's, and the last fails.
      only().click();
      await fixture.whenStable();
      only().click();
      await fixture.whenStable();
      const [every, newest] = schemaReads();
      every.flush({items: [...latest, withdrawn], next_cursor: null});
      await settleAll(fixture);
      unavailable(newest);
      await settleAll(fixture);
      // The list still shows the latest versions, so the box says so.
      expect(rows().length).toBe(5);
      expect(rows().map((row) => row[0])).not.toContain('org:item-type/market-brief@2');
      expect(only().checked).toBe(true);
      expect(visibleText(element.querySelector('.reg-failed .heading'))).toBe('baton could not load the latest versions');
    });

    it('sets the box back to every version when the list shows every version and the read of the latest fails', async () => {
      const {fixture, element, rows} = await openRegistry();
      const only = () => [...element.querySelectorAll('label.check')].find((one) => visibleText(one) === 'Only the latest version')!.querySelector('input') as HTMLInputElement;
      // Every version arrives and shows; the choice the list answers is now every version.
      only().click();
      await fixture.whenStable();
      const [every] = schemaReads();
      every.flush({items: [...latest, withdrawn], next_cursor: null});
      await settleAll(fixture);
      expect(rows().length).toBe(6);
      // Latest only again, and that read fails: the list of every version stays, and so does its choice.
      only().click();
      await fixture.whenStable();
      const [newest] = schemaReads();
      unavailable(newest);
      await settleAll(fixture);
      expect(rows().map((row) => row[0])).toContain('org:item-type/market-brief@2');
      expect(only().checked).toBe(false);
      expect(visibleText(element.querySelector('.reg-failed .heading'))).toBe('baton could not load the latest versions');
    });

    it('shows the list of the last choice when two answers arrive out of order', async () => {
      const {fixture, element, rows} = await openRegistry();
      const only = () => [...element.querySelectorAll('label.check')].find((one) => visibleText(one) === 'Only the latest version')!.querySelector('input') as HTMLInputElement;
      only().click();
      await fixture.whenStable();
      only().click();
      await fixture.whenStable();
      const [all, newest] = schemaReads();
      expect([all.request.params.get('latest'), newest.request.params.get('latest')]).toEqual(['false', 'true']);
      // The answer to the last choice comes first; the older one, every version, comes after and must not show.
      newest.flush({items: latest, next_cursor: null});
      await settleAll(fixture);
      all.flush({items: [...latest, withdrawn], next_cursor: null});
      await settleAll(fixture);
      expect(only().checked).toBe(true);
      expect(rows().map((row) => row[0])).not.toContain('org:item-type/market-brief@2');
      expect(rows().length).toBe(5);
    });

    it('narrows the list by kind and by where a document comes from, and says when nothing matches', async () => {
      const {fixture, element, rows} = await openRegistry();
      const pick = async (label: string, value: string) => {
        const select = [...element.querySelectorAll('label.field')].find((one) => visibleText(one).startsWith(label))!.querySelector('select') as HTMLSelectElement;
        select.value = value;
        select.dispatchEvent(new Event('change'));
        await fixture.whenStable();
      };
      await pick('Kind', 'item-type');
      expect(rows().map((row) => row[0])).toEqual(['org:item-type/market-brief@3', 'baton:item-type/research@1']);
      await pick('From', 'org');
      expect(rows().map((row) => row[0])).toEqual(['org:item-type/market-brief@3']);
      await pick('Kind', 'playbook');
      expect(rows()).toEqual([['No playbook from Acme']]);
    });

    it('lists every version, a withdrawn one with its fix, once Only the latest is off', async () => {
      const asked: string[] = [];
      const {fixture, element, rows, replyTo} = await openRegistry(asked);
      expect(asked).toEqual(['/v1/schemas?latest=true&limit=500']);
      const only = [...element.querySelectorAll('label.check')].find((one) => visibleText(one) === 'Only the latest version')!.querySelector('input') as HTMLInputElement;
      only.focus();
      only.click();
      await fixture.whenStable();
      // The list stays while every version loads, so the filters and the reader's focus stay where they were.
      expect(element.querySelector('.reg-tools')).not.toBeNull();
      await replyTo();
      expect(asked.at(-1)).toBe('/v1/schemas?latest=false&limit=500');
      expect(document.activeElement).toBe(only);
      expect(rows().slice(0, 2)).toEqual([
        ['org:item-type/market-brief@3', 'Item type', 'Acme', 'Version 3, Dec 20'],
        ['org:item-type/market-brief@2', 'Item type', 'Acme', 'Version 2, withdrawn Dec 20, fixed by version 3'],
      ]);
      // At 1440 px, beside the sidebar, the withdrawn version's words read whole.
      (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:1136px';
      await fixture.whenStable();
      const version = element.querySelectorAll('.defs-reg .row-item [data-label="Version"] .trunc')[1] as HTMLElement;
      expect(version.scrollWidth).toBeLessThanOrEqual(version.clientWidth + 1);
      // The context still counts definitions, one per name.
      expect(visibleText(element.querySelector('.page-head .context'))).toBe('5 definitions: 4 built in and 1 of Acme’s');
    });
  });

  it('says what still works when the lists cannot load', async () => {
    await signIn('member');
    const fixture = TestBed.createComponent(DefinitionsPage);
    await serve(fixture, {'/v1/item-types': 404});
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('bt-banner'))).toContain('Types and playbooks in use keep working.');
    expect(visibleText(element.querySelector('bt-banner button'))).toBe('Try again');
  });

  it('shows what a type asks for, its reference to copy and its versions', async () => {
    await signIn('member');
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'type');
    fixture.componentRef.setInput('key', 'research');
    await serve(fixture, {
      '/v1/item-types/research': research,
      '/v1/schemas/item-type/research/versions/1': {document: {description: 'Answer a question from sources (R41.3).', done_when: ['Every finding passed a fact check.']}},
      '/v1/schemas/item-type/research/versions': {items: [version('baton:item-type/research@1', 1, {namespace: 'baton', published_by: null, published_at: '2026-11-02T09:00:00Z'})], next_cursor: null},
      '/v1/playbooks/baton/single-step': {summary: summary('single-step', 'baton', 1, 'One step'), digest: 'd', document: {}},
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('h1'))).toBe('Research');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('A built-in type, prefix RS, version 1');
    expect(visibleText(element.querySelector('.card .meta.key'))).toBe('baton:item-type/research@1');
    expect(element.querySelector('.card header button')?.getAttribute('aria-label')).toBe('Copy the reference baton:item-type/research@1');
    const facts = [...element.querySelectorAll('.facts dt')].map((cell) => visibleText(cell));
    expect(facts).toEqual(['For', 'Done needs', 'Done when', 'Fields', 'Sections', 'Results', 'Procedure']);
    expect(visibleText(element.querySelectorAll('.facts dd')[0])).toBe('Answer a question from sources.');
    expect(visibleText(element.querySelector('.versions'))).toContain('Version 1 Current baton, Nov 2');
    await expectNoAxeViolations(element);
  });

  it('lists a playbook’s steps with who does each and where each outcome leads, and a withdrawn version with its fix', async () => {
    await signIn('member');
    // The reader works in Payments: the command to copy starts the playbook there.
    const loaded = TestBed.inject(Projects).load();
    answer('/v1/projects', {items: [project('acme/payments', 'Payments')], next_cursor: null});
    await loaded;
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'playbook');
    fixture.componentRef.setInput('namespace', 'org');
    fixture.componentRef.setInput('name', 'vendor-due-diligence');
    await serve(fixture, {
      '/v1/playbooks/org/vendor-due-diligence': vendor,
      '/v1/item-types/research': research,
      '/v1/schemas/playbook/vendor-due-diligence/versions': {
        items: [
          version('org:playbook/vendor-due-diligence@2', 2),
          version('org:playbook/vendor-due-diligence@1', 1, {withdrawn_at: '2026-12-20T09:12:00Z', withdrawn_by: 'org:playbook/vendor-due-diligence@2', withdraw_reason: {text: 'Step 2 asked for a legal review.', author: {id: 'mbr_omar', display_name: 'Omar Haddad'}}}),
        ],
        next_cursor: null,
      },
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 steps, 1 of them optional, for research items; version 1 is withdrawn');
    const steps = [...element.querySelectorAll('.steps-list .row-item')].map((row) => [...row.querySelectorAll('.cell')].map((cell) => visibleText(cell)));
    expect(steps).toEqual([
      ['1 Profile the vendor', 'Someone who does research', 'At least 1 finding', 'Done, then 2. Decide with the lead'],
      ['2 Decide with the lead', 'The requester, optional', '1 approval by a lead', 'Approved ends the run · Changes requested, back to 1. Profile the vendor'],
    ]);
    expect(visibleText(element.querySelector('.card footer bt-command code'))).toBe('baton playbook start vendor-due-diligence --project acme/payments');
    const versions = [...element.querySelectorAll('.versions .row-item')].map((row) => visibleText(row));
    expect(versions).toEqual(['Version 2 Current Omar Haddad, Dec 20', 'Version 1 Withdrawn Fixed by version 2 on Dec 20: “Step 2 asked for a legal review.” Omar Haddad']);
  });

  it('starts a project’s own playbook in that project, wherever the reader works', async () => {
    await signIn('member');
    const loaded = TestBed.inject(Projects).load();
    answer('/v1/projects', {items: [project('acme/payments', 'Payments'), project('acme/eu-fee-launch', 'Launch')], next_cursor: null});
    await loaded;
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'playbook');
    fixture.componentRef.setInput('namespace', 'org');
    fixture.componentRef.setInput('name', 'vendor-due-diligence');
    await serve(fixture, {'/v1/playbooks/org/vendor-due-diligence': {...vendor, summary: {...vendor.summary, project: 'prj_launch'}}, '/v1/item-types/research': research});
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('.card footer bt-command code'))).toBe('baton playbook start vendor-due-diligence --project acme/eu-fee-launch');
  });

  it('says there is no such type when the registry has none by that key', async () => {
    await signIn('member');
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'type');
    fixture.componentRef.setInput('key', 'nothing');
    await serve(fixture, {'/v1/item-types/nothing': 404});
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector('bt-banner'))).toContain('No such type');
    expect(element.querySelector('bt-banner a')?.getAttribute('href')).toBe('/org/work-types');
  });
});

describe('Withdraw a version (AC-274)', () => {
  const briefPage = {
    '/v1/item-types/market-brief': brief,
    '/v1/schemas/item-type/market-brief/versions': {
      items: [version('org:item-type/market-brief@3', 3, {kind: 'item-type', name: 'market-brief'}), version('org:item-type/market-brief@2', 2, {kind: 'item-type', name: 'market-brief'})],
      next_cursor: null,
    },
    '/v1/playbooks/baton/single-step': {summary: summary('single-step', 'baton', 1, 'One step'), digest: 'd', document: {}},
    '/v1/items': {items: [{id: 'MB-5'}, {id: 'MB-6'}], next_cursor: null, total: 2},
  };

  /** An admin signed in at 09:02 (40 minutes ago), or within 15 minutes; or a member. */
  async function openBrief(who: 'admin' | 'old-admin' | 'member'): Promise<ComponentFixture<DefinitionPage>> {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const signedIn = TestBed.inject(ConsoleSession).load();
    const base = me(who === 'member' ? 'member' : 'admin');
    answer('/v1/me', who === 'admin' ? {...base, principal: {...base.principal, admin_until: '2026-12-21T09:55:00Z'}} : {...base, principal: {...base.principal, signed_in_at: '2026-12-21T09:02:00Z'}});
    await signedIn;
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'type');
    fixture.componentRef.setInput('key', 'market-brief');
    await serve(fixture, briefPage);
    return fixture;
  }

  it('withdraws version 2 only for version 3, naming the items that stay valid, with a reason of 10 characters; version 3 says to publish a fix first', async () => {
    const fixture = await openBrief('admin');
    const element = fixture.nativeElement as HTMLElement;
    const rows = [...element.querySelectorAll('.versions .row-item')] as HTMLElement[];
    expect(rows[0].querySelector('button')).toBeNull();
    expect(visibleText(rows[0])).toContain('To withdraw version 3, publish a fixed version first.');
    const withdraw = rows[1].querySelector('button') as HTMLButtonElement;
    expect(visibleText(withdraw)).toBe('Withdraw…');
    withdraw.click();
    await serve(fixture, briefPage);
    const dialog = element.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1'))).toBe('Withdraw version 2 of Market brief?');
    expect([...dialog.querySelectorAll('#fixed-by option')].map((one) => visibleText(one as HTMLElement))).toEqual(['Version 3']);
    expect(visibleText(dialog.querySelector('.consequences'))).toContain('MB-5 and MB-6, written under version 2, stay valid and readable under it.');
    expect(visibleText(dialog.querySelector('.consequences'))).toContain('New items and writes that name version 2 are refused and told to use version 3.');
    const go = dialog.querySelector('button[type=submit]') as HTMLButtonElement;
    expect(visibleText(go)).toBe('Withdraw version 2');
    typeInto(dialog.querySelector('textarea'), 'Too short');
    await fixture.whenStable();
    expect(go.disabled).toBe(true);
    typeInto(dialog.querySelector('textarea'), 'Version 2 named the field regoin by mistake.');
    await fixture.whenStable();
    expect(go.disabled).toBe(false);
    go.click();
    const [post] = http().match((request) => request.url === '/v1/schemas/item-type/market-brief/versions/2:withdraw');
    expect(post.request.body).toEqual({fixed_by: 'org:item-type/market-brief@3', reason: 'Version 2 named the field regoin by mistake.'});
    post.flush(version('org:item-type/market-brief@2', 2, {kind: 'item-type', withdrawn_at: '2026-12-21T09:42:05Z', withdrawn_by: 'org:item-type/market-brief@3'}));
    await serve(fixture, briefPage);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Withdrew version 2 of Market brief. Writes are sent to version 3.');
  });

  it('asks an admin with an old sign-in to sign in again before withdrawing, keeping his reason (AC-273)', async () => {
    const fixture = await openBrief('old-admin');
    const element = fixture.nativeElement as HTMLElement;
    (element.querySelectorAll('.versions .row-item')[1].querySelector('button') as HTMLButtonElement).click();
    await serve(fixture, briefPage);
    const dialog = element.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    typeInto(dialog.querySelector('textarea'), 'Version 2 named the field regoin by mistake.');
    await fixture.whenStable();
    (dialog.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('.step-up'))).toContain('baton asks for this before changes to Acme’s definitions, which every new item and run follows.');
    expect(visibleText(dialog.querySelector('.step-up'))).toContain('Your reason is kept, and you come back here.');
    expect(http().match((request) => request.url.endsWith(':withdraw'))).toEqual([]);
  });

  it('names a project playbook’s project by its name when its maintainer must sign in again to withdraw', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const signedIn = TestBed.inject(ConsoleSession).load();
    const base = me('member');
    answer('/v1/me', {...base, principal: {...base.principal, signed_in_at: '2026-12-21T09:02:00Z'}});
    await signedIn;
    await withProjects(project('acme/market-study-eu', 'Market study', {id: 'prj_market'}));
    const page = {
      '/v1/playbooks/org/vendor-due-diligence': {...vendor, summary: {...vendor.summary, project: 'prj_market'}},
      '/v1/item-types/research': research,
      '/v1/schemas/playbook/vendor-due-diligence/versions': {items: [version('org:playbook/vendor-due-diligence@2', 2, {name: 'vendor-due-diligence'}), version('org:playbook/vendor-due-diligence@1', 1, {name: 'vendor-due-diligence'})], next_cursor: null},
    };
    const fixture = TestBed.createComponent(DefinitionPage);
    fixture.componentRef.setInput('kind', 'playbook');
    fixture.componentRef.setInput('namespace', 'org');
    fixture.componentRef.setInput('name', 'vendor-due-diligence');
    await serve(fixture, page);
    const element = fixture.nativeElement as HTMLElement;
    (element.querySelectorAll('.versions .row-item')[1].querySelector('button') as HTMLButtonElement).click();
    await serve(fixture, page);
    const dialog = element.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    typeInto(dialog.querySelector('textarea'), 'Version 1 skipped the vendor profile.');
    await fixture.whenStable();
    (dialog.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('.step-up'))).toContain('baton asks for this before changes to Market study’s playbooks, which every new run in it follows.');
  });

  it('offers a member no withdrawal', async () => {
    const fixture = await openBrief('member');
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelectorAll('.versions button')).toHaveLength(0);
    expect(visibleText(element.querySelector('.versions'))).not.toContain('To withdraw');
  });
});
