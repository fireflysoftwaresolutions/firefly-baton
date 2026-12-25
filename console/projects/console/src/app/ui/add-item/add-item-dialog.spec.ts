import {Component, viewChild} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import type {ItemType, Plan, Project} from 'baton-ui';
import {expectNoAxeViolations, openAfterEscapes, visibleText} from 'baton-ui/testing';
import {FakeEventSource, answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {AddItemDialog, type AddedItem} from './add-item-dialog';
import {accountableLine, addedToast, controlOf, createBody, kindGroups, kindHint, needsLine, partsOf, templateWords} from './add-item-model';

const type = (key: string, name: string, extra: Partial<ItemType> = {}): ItemType => ({
  key,
  name,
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
  ...extra,
});
const research = type('research', 'Research', {
  fields: [{name: 'due', label: 'Due', value_kind: 'date', required: false}],
  sections: [
    {name: 'question', label: 'Question', required: true},
    {name: 'scope', label: 'Scope', required: false},
    {name: 'sources_to_use', label: 'Sources to use', required: false},
  ],
  required_checks: [{kind: 'fact_check', on: 'finding', min: 1}],
});
const analysis = type('analysis', 'Analysis', {
  sections: [
    {name: 'question', label: 'Question', required: true},
    {name: 'inputs', label: 'Inputs', required: false},
  ],
  required_checks: [{kind: 'peer_review', min: 1}],
});
const documentKind = type('document', 'Document', {
  fields: [
    {name: 'audience', label: 'Audience', value_kind: 'text', required: true},
    {name: 'purpose', label: 'Purpose', value_kind: 'text', required: true},
  ],
  required_checks: [{kind: 'peer_review', on: 'document_version', min: 1}],
  required_approvals: [{count: 1, role: 'contributor'}],
});
const TYPES = [
  type('bug', 'Bug', {sections: [{name: 'symptom', label: 'Symptom', required: true}]}),
  type('task', 'Task', {sections: [{name: 'context', label: 'Context', required: false}]}),
  analysis,
  research,
  documentKind,
  type('market-brief', 'Market brief', {built_in: false, prefix: 'MB', template: 'org:item-type/market-brief@1'}),
  type('retired', 'Retired', {built_in: false, hidden: true}),
];
const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const raj = {id: 'mbr_raj', display_name: 'Raj Mehta'};
const plan = (id: string, title: string, extra: Partial<Plan> = {}): Plan =>
  ({
    id,
    title,
    kind: 'plan',
    project: 'prj_eu',
    state: 'approved',
    version: 3,
    owner: lea,
    owner_active: true,
    settings: {open_to_take: false, default_accountable: lea, milestone: {id: 'mst_pricing', name: 'Pricing proposal', due_date: '2027-01-15', state: 'open'}, version: 2},
    ...extra,
  }) as Plan;
const LAUNCH_PLAN = plan('P-ii8w0plan01', 'EU fee launch plan');
const DESK_PLAN = plan('P-ii8w0deskres', 'Market and desk research, EU', {state: 'draft', owner: ana, settings: {open_to_take: true, default_accountable: null, milestone: null, version: 1}});

describe('add work item model', () => {
  it('groups the kinds of work non-code first, the organization’s own last, and leaves hidden kinds out', () => {
    const groups = kindGroups(TYPES, 'Acme');
    expect(groups.map((group) => [group.label, group.types.map((one) => one.name)])).toEqual([
      ['Research and writing', ['Research', 'Document']],
      ['Data', ['Analysis']],
      ['Any work', ['Task']],
      ['Software', ['Bug']],
      ['Acme’s types', ['Market brief']],
    ]);
  });

  it('splits a template into its required parts and the optional ones, sections before fields', () => {
    const {required, optional} = partsOf(research);
    expect(required.map((part) => part.key)).toEqual(['section:question']);
    expect(optional.map((part) => [part.key, part.kind])).toEqual([
      ['section:scope', 'section'],
      ['section:sources_to_use', 'section'],
      ['field:due', 'date'],
    ]);
  });

  it('says what the kind is for, when it is done and what done needs, in plain words', () => {
    expect(needsLine(documentKind)).toBe('It needs a peer review of each document version and 1 approval.');
    expect(needsLine(type('deliverable', 'Deliverable', {required_approvals: [{count: 1, role: 'maintainer'}]}))).toBe('It needs 1 approval by a maintainer.');
    expect(needsLine(TYPES[1])).toBeNull();
    const words = templateWords({description: 'Answer a question from sources, with findings that cite them (R41.3).', done_when: ['Every finding has at least one citation, and every citation passed a fact check.']});
    expect(words.description).toBe('Answer a question from sources, with findings that cite them.');
    expect(kindHint(research, words)).toBe(
      'Answer a question from sources, with findings that cite them. Done when every finding has at least one citation, and every citation passed a fact check. It needs a fact check of each finding.',
    );
    expect(kindHint(TYPES[1], null)).toBe('A task work item.');
    // The type's own done-when, which a new item starts with, wins over the template document's.
    expect(kindHint({...research, done_when: ['Each section has its sources to use', 'A reviewer approved it']}, words)).toBe(
      'Answer a question from sources, with findings that cite them. Done when each section has its sources to use; a reviewer approved it. It needs a fact check of each finding.',
    );
  });

  it('names who answers for the item from its plan, and nobody in no plan', () => {
    expect(accountableLine(LAUNCH_PLAN)).toBe('Lea Park answers for it, as the plan’s default accountable. Its owner and its watchers are told.');
    expect(accountableLine(DESK_PLAN)).toBe('The plan has no default accountable, so nobody answers for it until someone sets one. Its owner, Ana Ruiz, and its watchers are told.');
    expect(accountableLine(null)).toBe('In no plan, nobody answers for it until someone sets its accountable.');
  });

  it('writes the create body from the filled parts only, with the template it follows and who does it', () => {
    const values = new Map<string, string | boolean>([
      ['section:question', '  What do card fees cost small merchants in Italy?  '],
      ['section:scope', ''],
      ['field:due', '2027-01-20'],
    ]);
    expect(createBody({project: 'prj_eu', type: research, title: ' IT fees ', values, who: {kind: 'person', member: 'mbr_ana', name: 'Ana Ruiz'}, plan: 'P-1', milestone: null, priority: 'high', state: 'ready'})).toEqual({
      project: 'prj_eu',
      type: 'research',
      template: 'baton:item-type/research@1',
      title: 'IT fees',
      state: 'ready',
      priority: 'high',
      plan: 'P-1',
      assignee_member: 'mbr_ana',
      description: {question: 'What do card fees cost small merchants in Italy?'},
      fields: {due: '2027-01-20'},
      due_date: '2027-01-20',
    });
    expect(createBody({project: 'prj_eu', type: TYPES[1], title: 'Notes', values: new Map(), who: {kind: 'team', team: 'team_payments', name: 'Payments team'}, plan: null, milestone: 'mst_1', priority: 'normal', state: 'backlog'})).toEqual({
      project: 'prj_eu',
      type: 'task',
      template: 'baton:item-type/task@1',
      title: 'Notes',
      state: 'backlog',
      priority: 'normal',
      milestone: 'mst_1',
      assignee_team: 'team_payments',
    });
  });

  it('maps a refusal’s pointer to its control and confirms where the item went', () => {
    expect(controlOf('/fields/due')).toBe('field:due');
    expect(controlOf('/description/question')).toBe('section:question');
    expect(controlOf('/plan')).toBe('plan');
    expect(controlOf('/labels/0')).toBeNull();
    expect(addedToast('IT fees', 'ready', {kind: 'nobody'})).toBe('Added IT fees to Ready, with nobody on it yet.');
    expect(addedToast('IT fees', 'ready', {kind: 'me', member: 'mbr_lea', name: 'Lea Park'})).toBe('Added IT fees to Ready, on your lane.');
    expect(addedToast('IT fees', 'ready', {kind: 'agent', agent: 'agt_1', name: 'Ana Ruiz · Claude', person: 'Ana Ruiz'})).toBe('Added IT fees to Ready, for Ana Ruiz · Claude.');
    expect(addedToast('IT fees', 'backlog', {kind: 'person', member: 'mbr_ana', name: 'Ana Ruiz'})).toBe('Added IT fees to Backlog.');
  });
});

@Component({imports: [AddItemDialog], template: `<bt-add-item-dialog [project]="project" (added)="added.push($event)" />`})
class Host {
  project: Project | null = null;
  readonly added: AddedItem[] = [];
  readonly dialog = viewChild.required(AddItemDialog);
}

interface Server {
  readonly creates: TestRequest[];
  types: ItemType[];
  plans: Plan[];
}

/** Answers what the dialog reads; POST /v1/items is left open for the test to answer. */
async function serve(fixture: {whenStable(): Promise<unknown>}, server: Server): Promise<void> {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true)) {
      const url = request.request.url;
      if (url === '/v1/items' && request.request.method === 'POST') {
        server.creates.push(request);
        continue;
      }
      if (url === '/v1/item-types') request.flush(server.types);
      else if (url === '/v1/schemas/item-type/research/versions/1') request.flush({ref: research.template, document: {description: 'Answer a question from sources, with findings that cite them (R41.3).', done_when: ['Every finding has at least one citation, and every citation passed a fact check.']}});
      else if (url === '/v1/plans') request.flush({items: server.plans, next_cursor: null});
      else if (url === '/v1/projects/prj_eu/milestones') request.flush({items: [{id: 'mst_pricing', name: 'Pricing proposal', due_date: '2027-01-15', state: 'open'}, {id: 'mst_launch', name: 'Public launch', due_date: '2027-02-02', state: 'open'}], next_cursor: null});
      else if (url === '/v1/projects/prj_eu/grants') request.flush([{member: raj, role: 'contributor'}]);
      else if (url === '/v1/members')
        request.flush({
          items: [
            {...me().member, capabilities: ['writing', 'review']},
            {...me().member, ...ana, capabilities: ['research', 'writing']},
            {...me().member, ...raj, capabilities: ['software'], availability: {away: true, until: '2027-01-06', next: null}},
          ],
          next_cursor: null,
        });
      else if (url === '/v1/agents') request.flush({items: [{id: 'agt_ana', host_kind: 'mcp:claude-ai', label: 'Claude', member: ana, capabilities: ['research'], version: 1}], next_cursor: null});
      else if (url === '/v1/teams') request.flush({items: [{id: 'team_payments', name: 'Payments', archived: false, version: 1, members: [{member: lea, role: 'lead'}, {member: ana, role: 'member'}]}], next_cursor: null});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(options: {project?: Project | null; types?: ItemType[]; plans?: Plan[]} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('member'));
  await signedIn;
  const launch = project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', your_role: 'maintainer', default_item_type: 'research', time_zone: 'Europe/Madrid'});
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [launch, project('acme/payments', 'Payments', {id: 'prj_pay', your_role: 'viewer'})], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.project = options.project === undefined ? launch : options.project;
  await fixture.whenStable();
  const server: Server = {creates: [], types: options.types ?? TYPES, plans: options.plans ?? [LAUNCH_PLAN, DESK_PLAN]};
  fixture.componentInstance.dialog().open();
  await serve(fixture, server);
  const element = fixture.nativeElement as HTMLElement;
  const dialog = element.querySelector('dialog') as HTMLDialogElement;
  const control = (label: string) => [...dialog.querySelectorAll('label')].find((one) => one.textContent?.trim().startsWith(label))!.control as HTMLInputElement & HTMLSelectElement & HTMLTextAreaElement;
  const type = async (label: string, text: string) => {
    const input = control(label);
    input.value = text;
    input.dispatchEvent(new Event('input', {bubbles: true}));
    input.dispatchEvent(new Event('change', {bubbles: true}));
    await fixture.whenStable();
  };
  const leave = async (label: string) => {
    control(label).dispatchEvent(new FocusEvent('blur'));
    await fixture.whenStable();
  };
  const add = () => dialog.querySelector('button[type=submit]') as HTMLButtonElement;
  const button = (name: string) => [...dialog.querySelectorAll('button')].find((one) => one.textContent?.trim() === name) as HTMLButtonElement;
  return {fixture, element, dialog, control, type, leave, add, button, server, host: fixture.componentInstance};
}

describe('AddItemDialog', () => {
  it('opens on the project’s default kind with its template: the required parts, the optional ones folded, and what done needs', async () => {
    const {fixture, dialog, control} = await render();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector('h1')?.textContent).toBe('Add work item to EU fee launch');
    expect(control('Kind of work').value).toBe('research');
    expect([...control('Kind of work').querySelectorAll('optgroup')].map((group) => group.label)).toEqual(['Research and writing', 'Data', 'Any work', 'Software', 'Acme’s types']);
    expect(visibleText(dialog.querySelector('.field .hint'))).toBe(
      'Answer a question from sources, with findings that cite them. Done when every finding has at least one citation, and every citation passed a fact check. It needs a fact check of each finding.',
    );
    const more = dialog.querySelector('details.more') as HTMLDetailsElement;
    expect(more.open).toBe(false);
    expect(visibleText(more.querySelector('summary'))).toBe('More from the research template: Scope, Sources to use, Due');
    expect([...dialog.querySelectorAll(':scope form > .field > label')].map((label) => label.textContent?.trim())).toEqual(['Kind of work', 'Title', 'Question']);
    expect(control('Plan').value).toBe('P-ii8w0plan01');
    expect(control('Milestone').value).toBe('mst_pricing');
    expect(control('Priority').value).toBe('normal');
    expect(visibleText(dialog.querySelector('.accountable'))).toBe('Lea Park answers for it, as the plan’s default accountable. Its owner and its watchers are told.');
    expect((dialog.querySelector('input[value=ready]') as HTMLInputElement).checked).toBe(true);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  // AC-349 (in part): the console's add work item dialog refuses an item without its template's required parts.
  it('adds nothing until the title and every required part are written, and says what is missing on leaving it', async () => {
    const {dialog, type, leave, add} = await render();
    expect(add().disabled).toBe(true);
    await type('Title', 'IT fees');
    expect(add().disabled).toBe(true);
    await leave('Question');
    expect(visibleText(dialog.querySelector('.field .error'))).toBe('Write the question this research answers.');
    await type('Question', 'What do card fees cost small merchants in Italy?');
    expect(dialog.querySelector('.field .error')).toBeNull();
    expect(add().disabled).toBe(false);
  });

  it('keeps the title and the parts both kinds share when the kind changes, and drops the rest', async () => {
    const {fixture, dialog, control, type} = await render();
    await type('Title', 'IT fees');
    await type('Question', 'What do card fees cost in Italy?');
    (dialog.querySelector('details.more') as HTMLDetailsElement).open = true;
    await fixture.whenStable();
    await type('Scope', 'Card-present only');
    control('Kind of work').value = 'analysis';
    control('Kind of work').dispatchEvent(new Event('change', {bubbles: true}));
    await fixture.whenStable();
    expect(control('Title').value).toBe('IT fees');
    expect(control('Question').value).toBe('What do card fees cost in Italy?');
    expect(visibleText(dialog.querySelector('details.more summary'))).toBe('More from the analysis template: Inputs');
    expect(visibleText(dialog.querySelector('.field .hint'))).toBe('It needs a peer review.');
  });

  it('offers who does it, the reader first, and says what happens to the item', async () => {
    const {fixture, dialog} = await render();
    const who = dialog.querySelector('[role=group]') as HTMLElement;
    expect(visibleText(who.querySelector('.pick-btn'))).toBe('Nobody yet');
    expect(visibleText(who.querySelector('.hint'))).toBe('It waits in Nobody yet; anyone in EU fee launch can take it.');
    (who.querySelector('.pick-btn') as HTMLButtonElement).click();
    await fixture.whenStable();
    const names = [...who.querySelectorAll('.opt-row .name')].map((one) => one.textContent);
    expect(names).toEqual(['Lea Park', 'Ana Ruiz', 'Raj Mehta', 'Payments team', 'Ana Ruiz · Claude']);
    expect(visibleText(who.querySelector('.opt-row .sub'))).toBe('You. Writing and review');
    expect(visibleText(who.querySelectorAll('.opt-row')[2].querySelector('.away'))).toBe('Away until Jan 6');
    ([...who.querySelectorAll('.opt-row')][1] as HTMLButtonElement).click();
    await fixture.whenStable();
    expect(visibleText(who.querySelector('.pick-btn'))).toBe('Ana Ruiz');
    expect(visibleText(who.querySelector('.hint'))).toBe('Ana Ruiz is told and finds it in their inbox and on their lane.');
  });

  // AC-349 (in part): the console creates the item from its template's parts and says where it went.
  it('adds the item with its template’s parts, closes, and says where it went', async () => {
    const {fixture, dialog, type, add, server, host} = await render();
    await type('Title', 'IT fees');
    await type('Question', 'What do card fees cost small merchants in Italy?');
    (dialog.querySelector('input[value=backlog]') as HTMLInputElement).click();
    await fixture.whenStable();
    add().click();
    await serve(fixture, server);
    expect(server.creates.length).toBe(1);
    expect(server.creates[0].request.body).toEqual({
      project: 'prj_eu',
      type: 'research',
      template: 'baton:item-type/research@1',
      title: 'IT fees',
      state: 'backlog',
      priority: 'normal',
      plan: 'P-ii8w0plan01',
      milestone: 'mst_pricing',
      description: {question: 'What do card fees cost small merchants in Italy?'},
    });
    expect(server.creates[0].request.headers.get('Idempotency-Key')).toBeTruthy();
    server.creates[0].flush({id: 'RS-iitfees00001', title: 'IT fees', state: 'backlog'});
    await fixture.whenStable();
    expect(dialog.open).toBe(false);
    expect(host.added.map((one) => [one.item.id, one.toast, one.state])).toEqual([['RS-iitfees00001', 'Added IT fees to Backlog.', 'backlog']]);
  });

  it('stays open on Escape while it adds the item', async () => {
    const {fixture, dialog, type, add, server} = await render();
    await type('Title', 'IT fees');
    await type('Question', 'What do card fees cost small merchants in Italy?');
    await userEvent.click(add());
    await serve(fixture, server);
    // baton has not answered the add yet.
    expect(server.creates.length).toBe(1);
    expect(await openAfterEscapes(dialog)).toBe(true);
  });

  it('shows a part the template refuses under that part, opening the folded parts, and keeps what was typed', async () => {
    const {fixture, dialog, type, add, server, control} = await render();
    await type('Title', 'IT fees');
    await type('Question', 'What do card fees cost in Italy?');
    add().click();
    await serve(fixture, server);
    server.creates[0].flush(
      {type: 'https://baton.firefly.dev/problems/validation', title: 'invalid', status: 422, errors: [{pointer: '/fields/due', message: 'Due must be a date after today.'}]},
      {status: 422, statusText: 'Unprocessable'},
    );
    await serve(fixture, server);
    expect((dialog.querySelector('details.more') as HTMLDetailsElement).open).toBe(true);
    expect(control('Due').getAttribute('aria-invalid')).toBe('true');
    expect(visibleText(control('Due').parentElement!.querySelector('.error'))).toBe('Due must be a date after today.');
    expect(document.activeElement).toBe(control('Due'));
    expect(control('Question').value).toBe('What do card fees cost in Italy?');
    expect(dialog.open).toBe(true);
  });

  it('says who may add to a plan when baton refuses it there, and moves focus to the plan', async () => {
    const {fixture, dialog, type, add, server, control} = await render();
    await type('Title', 'IT fees');
    await type('Question', 'What do card fees cost in Italy?');
    add().click();
    await serve(fixture, server);
    server.creates[0].flush({type: 'https://baton.firefly.dev/problems/forbidden', title: 'forbidden', status: 403}, {status: 403, statusText: 'Forbidden'});
    await serve(fixture, server);
    expect(visibleText(dialog.querySelector('[role=alert]'))).toBe('Only the plan’s owner, a maintainer or an admin adds work to EU fee launch plan. Add it in no plan, or ask Lea Park.');
    expect(document.activeElement).toBe(control('Plan'));
  });

  it('says the console’s own sentence when baton refuses to add it, never the server’s text', async () => {
    const {fixture, dialog, type, add, server} = await render();
    await type('Title', 'IT fees');
    await type('Question', 'What do card fees cost in Italy?');
    add().click();
    await serve(fixture, server);
    server.creates[0].flush(
      {type: 'https://baton.firefly.dev/problems/archived-project', title: 'Archived project', status: 409, detail: 'project prj_01jf archived; writes refused'},
      {status: 409, statusText: 'Conflict'},
    );
    await serve(fixture, server);
    expect(visibleText(dialog.querySelector('[role=alert]'))).toBe('EU fee launch is archived: it takes no new claims or changes.');
    expect([...dialog.querySelectorAll('button')].some((one) => visibleText(one) === 'Copy details')).toBe(false);
  });

  it('offers Copy details beside the sentence when baton fails to add it with an error the console has no sentence for', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => void writes.push(text));
    const {fixture, dialog, type, add, server} = await render();
    await type('Title', 'IT fees');
    await type('Question', 'What do card fees cost in Italy?');
    add().click();
    await serve(fixture, server);
    server.creates[0].flush(
      {type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500, detail: 'KeyError: plan_id', instance: 'req-8d2c4e6a0b1f3957'},
      {status: 500, statusText: 'Internal Server Error'},
    );
    await serve(fixture, server);
    const alert = dialog.querySelector<HTMLElement>('[role=alert]')!;
    expect(visibleText(alert)).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    const copy = [...dialog.querySelectorAll('button')].find((one) => visibleText(one) === 'Copy details')!;
    expect(copy.classList.contains('quiet')).toBe(false);
    expect(alert.contains(copy)).toBe(false);
    copy.click();
    await fixture.whenStable();
    expect(writes[0]).toMatch(/^type: unavailable\nstatus: 500\ntime: \S+\nrequest: req-8d2c4e6a0b1f3957$/);
  });

  it('keeps what was typed when baton does not answer, and retries with the same key', async () => {
    const {fixture, dialog, type, add, server} = await render();
    await type('Title', 'IT fees');
    await type('Question', 'What do card fees cost in Italy?');
    add().click();
    await serve(fixture, server);
    server.creates[0].error(new ProgressEvent('error'), {status: 0, statusText: ''});
    await serve(fixture, server);
    expect(visibleText(dialog.querySelector('[role=alert]'))).toBe('baton did not answer, so nothing was added. What you wrote is kept; try again.');
    add().click();
    await serve(fixture, server);
    expect(server.creates.length).toBe(2);
    expect(server.creates[1].request.headers.get('Idempotency-Key')).toBe(server.creates[0].request.headers.get('Idempotency-Key'));
  });

  it('says what the status means when baton answers with no problem detail, rather than that it did not answer', async () => {
    const {fixture, dialog, type, add, server} = await render();
    await type('Title', 'IT fees');
    await type('Question', 'What do card fees cost in Italy?');
    add().click();
    await serve(fixture, server);
    server.creates[0].flush(null, {status: 404, statusText: 'Not Found'});
    await serve(fixture, server);
    expect(visibleText(dialog.querySelector('[role=alert]'))).toBe('This no longer exists, or you cannot see it.');
  });

  it('asks before leaving with anything typed: Keep writing stays, Discard closes', async () => {
    const {fixture, dialog, type, button} = await render();
    await type('Title', 'IT fees');
    button('Cancel').click();
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('.discard-ask'))).toBe('Discard this work item? What you wrote is not kept.');
    expect(document.activeElement).toBe(button('Keep writing'));
    button('Keep writing').click();
    await fixture.whenStable();
    expect(dialog.querySelector('.discard-ask')).toBeNull();
    const escape = new Event('cancel', {cancelable: true});
    dialog.dispatchEvent(escape);
    await fixture.whenStable();
    expect(escape.defaultPrevented).toBe(true);
    button('Discard').click();
    await fixture.whenStable();
    expect(dialog.open).toBe(false);
  });

  it('closes at once when nothing is typed', async () => {
    const {fixture, dialog, button} = await render();
    button('Cancel').click();
    await fixture.whenStable();
    expect(dialog.open).toBe(false);
  });

  it('follows a new template version published while it is open, and marks the new parts', async () => {
    const {fixture, dialog, type, server} = await render();
    TestBed.inject(LiveStream).connect();
    await type('Title', 'IT fees');
    server.types = TYPES.map((one) => (one.key === 'research' ? {...research, version: 2, template: 'baton:item-type/research@2', fields: [...research.fields, {name: 'market', label: 'Market', value_kind: 'text', required: true}]} : one));
    FakeEventSource.last?.open();
    FakeEventSource.last?.send('item_type.changed', {key: 'research'});
    await serve(fixture, server);
    expect(visibleText(dialog.querySelector('bt-banner'))).toContain('The research template has a new version, 2');
    const market = [...dialog.querySelectorAll('label')].find((one) => one.textContent?.includes('Market'))!;
    expect(visibleText(market.querySelector('.new'))).toBe('New');
  });

  it('asks for the project when it opens from My work, offering only those the reader may add to', async () => {
    const {dialog, control} = await render({project: null});
    expect(dialog.querySelector('h1')?.textContent).toBe('Add work item to EU fee launch');
    expect([...control('Project').options].map((option) => option.textContent)).toEqual(['EU fee launch']);
  });
});
