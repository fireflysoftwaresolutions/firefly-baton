import {TestBed} from '@angular/core/testing';
import {page, userEvent} from 'vitest/browser';
import type {Claim, ClaimsMap, ClaimsMapNode, Handoff, SourceBinding} from 'baton-ui';
import {ana, ben, claim, expectNoAxeViolations, holder, lea, spokenText, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {ClaimsMapPage} from './claims-map';

const path = (patterns: string[]) => ({kind: 'path' as const, patterns, branches: '**', source: 'github.com/acme/payments'});
const anaApi = claim({id: 'clm_ana_api', resource: path(['src/api/**']), resource_key: 'k:api', queue_length: 1, carried_by: 'hof_refunds'});
const benWaits = claim({id: 'clm_ben_wait', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, holder: holder(ben), resource: path(['src/api/users.py']), resource_key: 'k:users'});
const benArch = claim({id: 'clm_ben_arch', mode: 'shared', holder: holder(ben), resource: path(['docs/architecture.md']), resource_key: 'k:arch', queue_length: 0});
const leaArch = claim({id: 'clm_lea_arch', mode: 'shared', holder: holder(lea), resource: path(['docs/architecture.md']), resource_key: 'k:arch', queue_length: 0});
const claims = [anaApi, benWaits, benArch, leaArch];

const summary = (one: Claim) => ({claim: one.id, mode: one.mode, holder: one.holder, lease_end: one.lease_end ?? {at: '2026-12-21T10:00:00Z', seconds_remaining: 1100}, queue_length: one.queue_length});
const node = (nodePath: string, kind: ClaimsMapNode['kind'], children: number, on: Claim[] = [], touched: string | null = null): ClaimsMapNode => ({path: nodePath, kind, children, claims: on.map(summary), recently_touched_at: touched});
const map = (nodes: ClaimsMapNode[]): ClaimsMap => ({project: 'prj_payments', source: 'src_payments', root: '', nodes, built_from: 'claims and journaled paths of the last 30 days'});
const fullMap = map([
  node('src', 'dir', 2),
  node('src/api', 'dir', 2, [anaApi]),
  node('src/api/users.py', 'file', 0, [benWaits], '2026-12-21T09:31:00Z'),
  node('src/api/refunds.py', 'file', 0, [], '2026-12-21T09:12:00Z'),
  node('src/billing', 'dir', 1),
  node('docs', 'dir', 1),
  node('docs/architecture.md', 'file', 0, [benArch, leaArch]),
]);
const binding = (id: string, url: string): SourceBinding => ({id: `bnd_${id}`, project: 'prj_payments', source: {id: `src_${id}`, kind: 'git', normalized_url: url, display_url: url}, path_prefix: ''});
const handoff = {
  id: 'hof_refunds',
  sender: {member: ana, agent: null, device: null, session: null, trust: 'device_hook', at: '2026-12-21T09:00:00Z'},
  sender_kind: 'session',
  receiver: {kind: 'member', member: {id: 'mbr_lea', display_name: 'Lea Park'}},
  state: 'proposed',
  claims: [anaApi],
  items: [],
  runs: [],
  context: {},
  evidence: [],
  expires_at: {at: '2026-12-22T01:00:00Z', seconds_remaining: 55_000},
  created_at: '2026-12-21T09:00:00Z',
  version: 1,
} as Handoff;

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  for (let round = 0; round < 4; round++) {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function open(options: {mapAnswer?: ClaimsMap | 'error' | 'denied'; bindings?: SourceBinding[]; query?: Record<string, string>} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('admin'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [project('acme/payments', 'Payments')], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(ClaimsMapPage);
  fixture.componentRef.setInput('owner', 'acme');
  fixture.componentRef.setInput('repo', 'payments');
  for (const [key, value] of Object.entries(options.query ?? {})) fixture.componentRef.setInput(key, value);
  await settle(fixture);
  answer('/v1/projects/prj_payments/sources', options.bindings ?? [binding('payments', 'github.com/acme/payments')]);
  answer('/v1/claims', {items: claims, next_cursor: null});
  answer('/v1/projects/prj_payments/policy', {project: 'prj_payments', version: 6, document: {}, effective: {exempt_paths: ['uv.lock'], shared_paths: ['CHANGELOG.md'], enforcement: 'advise'}, overrides: [], created_at: '2026-12-18T09:00:00Z'});
  await settle(fixture);
  const reply = options.mapAnswer ?? fullMap;
  if (reply === 'error') answer('/v1/projects/prj_payments/claims-map', {type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 500}, 500);
  else if (reply === 'denied') answer('/v1/projects/prj_payments/claims-map', {type: 'https://baton.firefly.dev/problems/forbidden', title: 'forbidden', status: 403}, 403);
  else answer('/v1/projects/prj_payments/claims-map', reply);
  await settle(fixture);
  answer('/v1/handoffs/hof_refunds', handoff);
  await settle(fixture);
  const element = fixture.nativeElement as HTMLElement;
  const items = () => [...element.querySelectorAll<HTMLElement>('[role=treeitem]')];
  const item = (id: string) => items().find((one) => one.dataset['id'] === id);
  return {fixture, element, items, item};
}

describe('ClaimsMapPage', () => {
  afterEach(async () => {
    http().match(() => true);
    await page.viewport(1440, 900);
  });

  it('answers with the claims listed and who waits for what, a shared resource once', async () => {
    const {element} = await open();
    expect(visibleText(element.querySelector('.answer'))).toBe('2 claims in Payments. 1 has someone waiting: Ben Okafor waits for src/api/users.py.');
    expect(visibleText(element.querySelector('.source-one'))).toBe('Source github.com/acme/payments');
  });

  it('shows the tree with directories open where claims sit, batons named by holder when the claim is the path', async () => {
    const {item} = await open();
    expect(item('src')?.getAttribute('aria-expanded')).toBe('true');
    expect(item('src/api')?.getAttribute('aria-expanded')).toBe('true');
    expect(item('src/billing')?.getAttribute('aria-expanded')).toBe('false');
    expect(visibleText(item('src/api/users.py')!.querySelector('.baton'))).toBe('Ben');
    expect(visibleText(item('docs/architecture.md')!.querySelector('.baton'))).toBe('2 holders');
    expect(visibleText(item('src/api')!.querySelector(':scope > .node .baton'))).toBe('src/api/**');
    const description = document.getElementById(item('src/api')!.getAttribute('aria-describedby')!);
    expect(description?.textContent).toBe('src/api, directory, 1 claim: exclusive, Ana Ruiz, until 10:52, 1 waiting, on src/api/**');
  });

  it('opens a node’s only claim in the panel beside the tree without moving focus, and F6 moves between them', async () => {
    const {fixture, element, item} = await open();
    item('src/api')!.focus();
    await userEvent.keyboard('{Enter}');
    await settle(fixture);
    fixture.componentRef.setInput('node', 'src/api');
    fixture.componentRef.setInput('claim', 'clm_ana_api');
    await settle(fixture);
    answer('/v1/claims/clm_ana_api', anaApi);
    await settle(fixture);
    answer('/v1/claims/clm_ana_api/queue', [benWaits]);
    answer('/v1/sessions/ses_1', {});
    answer('/v1/projects/prj_payments/policy', {effective: {enforcement: 'advise'}});
    answer('/v1/handoffs/hof_refunds', handoff);
    await settle(fixture);
    expect(document.activeElement).toBe(item('src/api'));
    const pane = element.querySelector('.pane') as HTMLElement;
    expect(visibleText(pane.querySelector('h2'))).toBe('src/api/**');
    await userEvent.keyboard('{F6}');
    expect(document.activeElement).toBe(pane.querySelector('h2'));
    await userEvent.keyboard('{F6}');
    expect(document.activeElement).toBe(item('src/api'));
  });

  it('filters the tree as the reader types a path, opening the branches that match', async () => {
    const {fixture, element, items} = await open();
    const find = element.querySelector('#find-path') as HTMLInputElement;
    await userEvent.fill(find, 'refunds');
    await settle(fixture);
    expect(items().map((one) => one.dataset['id'])).toEqual(['src', 'src/api', 'src/api/refunds.py']);
  });

  it('shows only the paths with someone waiting', async () => {
    const {fixture, items} = await open({query: {show: 'waiting'}});
    await settle(fixture);
    expect(items().map((one) => one.dataset['id'])).toEqual(['src', 'src/api', 'src/api/users.py']);
  });

  it('switches to a claims table with sortable headers and column names kept on phones', async () => {
    const {fixture, element} = await open({query: {view: 'table'}});
    const table = element.querySelector('table') as HTMLTableElement;
    expect(visibleText(table.querySelector('caption'))).toBe('Claims in Payments, github.com/acme/payments');
    const headers = [...table.querySelectorAll('th')];
    expect(headers[0].getAttribute('aria-sort')).toBe('ascending');
    (headers[2].querySelector('button') as HTMLButtonElement).click();
    await settle(fixture);
    expect(headers[2].getAttribute('aria-sort')).toBe('ascending');
    expect(headers[0].getAttribute('aria-sort')).toBe('none');
    expect([...table.querySelectorAll('tbody tr')].map((row) => visibleText(row.querySelector('[data-label=Holder]')).split(' ·')[0])).toEqual(['Ana Ruiz', 'Ben Okafor', 'Ben Okafor', 'Lea Park']);
    await page.viewport(390, 844);
    await settle(fixture);
    expect(getComputedStyle(table.querySelector('thead')!).display).toBe('none');
    const sortBy = element.querySelector('.sortbar select') as HTMLSelectElement;
    expect(getComputedStyle(element.querySelector('.sortbar')!).display).toBe('grid');
    sortBy.value = 'path';
    sortBy.dispatchEvent(new Event('change'));
    await settle(fixture);
    expect(headers[0].getAttribute('aria-sort')).toBe('ascending');
    expect(getComputedStyle(table.querySelector('td[data-label=Mode]')!, '::before').content).toBe('"Mode"');
    await expectNoAxeViolations(element);
  });

  it('says what to do when the map is empty, cannot load, or the project is not visible', async () => {
    const empty = await open({mapAnswer: map([])});
    expect(visibleText(empty.element.querySelector('.answer'))).toBe('No claims and no recent edits in Payments.');
    expect(visibleText(empty.element.querySelector('bt-empty p'))).toBe('Paths appear here when an agent claims or edits them through baton.');
    TestBed.resetTestingModule();
    const failed = await open({mapAnswer: 'error'});
    expect(visibleText(failed.element.querySelector('[role=alert]'))).toContain('baton could not load the claims map. Your agents keep working; the map retries in 10 seconds.');
    TestBed.resetTestingModule();
    const denied = await open({mapAnswer: 'denied'});
    expect(visibleText(denied.element.querySelector('.answer'))).toBe('Payments is visible to its team only.');
  });

  it('points to the source that has claims when this one has none', async () => {
    const {element} = await open({
      bindings: [binding('docs', 'github.com/acme/payments-docs'), binding('payments', 'github.com/acme/payments')],
      mapAnswer: map([node('guides', 'dir', 0)]),
    });
    expect(visibleText(element.querySelector('.answer'))).toBe('No claims in github.com/acme/payments-docs. 2 claims in github.com/acme/payments.');
    expect(visibleText(element.querySelector('.elsewhere button'))).toBe('Show github.com/acme/payments');
    expect(element.querySelector('select')).not.toBeNull();
  });

  it('reads well to screen readers and passes the automated checks', async () => {
    const {element, item} = await open();
    expect(spokenText(item('src/api')!.querySelector('.name')!)).toBe('api/');
    await expectNoAxeViolations(element, {skip: ['label-content-name-mismatch']});
  });
});
