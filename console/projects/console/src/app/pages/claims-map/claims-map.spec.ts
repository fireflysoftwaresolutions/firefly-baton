import {TestBed} from '@angular/core/testing';
import {page, userEvent} from 'vitest/browser';
import type {Claim, ClaimsMap, ClaimsMapNode, SourceBinding} from 'baton-ui';
import {ana, ben, claim, expectNoAxeViolations, holder, lea, spokenText, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {ClaimsMapPage} from './claims-map';

const report = 'https://acme.sharepoint.com/sites/pricing/EU fee report.docx';
const section = (heading: string) => ({kind: 'doc_part' as const, document: 'EU fee report.docx', uri: report, part: {scheme: 'heading' as const, path: [heading], label: heading}, branches: '**'});
const leaMarket = claim({id: 'clm_market', holder: holder(lea), resource: section('2 Market size'), resource_key: 'k:market', granted_at: '2026-12-21T09:04:00Z', queue_length: 0, enforcement: 'advisory'});
const leaFees = claim({id: 'clm_fees', holder: holder(lea), resource: section('3 Fees by country'), resource_key: 'k:fees', granted_at: '2026-12-21T09:12:00Z', queue_length: 1, enforcement: 'advisory'});
const benWaits = claim({id: 'clm_ben_fees', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, granted_at: null, requested_at: '2026-12-21T09:31:00Z', holder: holder(ben), resource: section('3 Fees by country'), resource_key: 'k:fees'});
const benOrders = claim({id: 'clm_orders', holder: holder(ben), resource: {kind: 'dataset', dataset: {namespace: 'sales', name: 'orders'}, branches: '**'}, resource_key: 'k:orders', queue_length: 0});
const anaQuestion = claim({id: 'clm_q', holder: holder(ana), resource: {kind: 'named', named: 'question:eu-fees-de', branches: '**'}, resource_key: 'k:q', queue_length: 0});
const engineSource = 'github.com/acme/fee-engine';
const caraCaps = claim({
  id: 'clm_caps',
  holder: holder({id: 'mbr_cara', display_name: 'Cara Lind'}, {session: {id: 'ses_cara', host_kind: 'claude_code', started_at: '2026-12-21T08:07:00Z', state: 'stale'}}),
  resource: {kind: 'path', patterns: ['src/fees/caps/**'], branches: '**', source: engineSource},
  resource_key: 'k:caps',
  lease_end: {at: '2026-12-21T09:43:05Z', seconds_remaining: 60},
  queue_length: 0,
});
const raviWhole = claim({id: 'clm_whole', holder: holder(lea), resource: {kind: 'path', patterns: ['**'], branches: '**', source: engineSource}, resource_key: 'k:whole', mode: 'intent', queue_length: 0});
const claims = [leaMarket, leaFees, benWaits, benOrders, anaQuestion, caraCaps, raviWhole];

const bind = (id: string, kind: SourceBinding['source']['kind'], url: string, display: string, extra: Partial<SourceBinding['source']> = {}): SourceBinding => ({
  id: `bnd_${id}`,
  project: 'prj_launch',
  source: {id: `src_${id}`, kind, normalized_url: url, display_url: display, ...extra},
  path_prefix: '',
});
const bindings = [
  bind('pricing', 'documents', 'acme.sharepoint.com/sites/pricing', 'Pricing', {provider: 'sharepoint'}),
  bind('benchmarks', 'corpus', 'baton://corpus/eu-fee-benchmarks', 'EU fee benchmarks', {corpus_version: 3}),
  bind('analytics', 'dataset', 'bigquery://acme-analytics/sales', 'acme-analytics', {provider: 'bigquery'}),
  bind('engine', 'git', engineSource, engineSource),
];
const summary = (one: Claim) => ({claim: one.id, mode: one.mode, holder: one.holder, lease_end: one.lease_end ?? {at: '2026-12-21T10:00:00Z', seconds_remaining: 0}, queue_length: one.queue_length});
const node = (nodePath: string, kind: ClaimsMapNode['kind'], children: number, on: Claim[] = [], touched: string | null = null): ClaimsMapNode => ({path: nodePath, kind, children, claims: on.map(summary), recently_touched_at: touched});
const engineMap: ClaimsMap = {
  project: 'prj_launch',
  source: 'src_engine',
  root: '',
  root_claims: [summary(raviWhole)],
  nodes: [node('src', 'dir', 1), node('src/fees', 'dir', 1), node('src/fees/caps', 'dir', 0, [caraCaps])],
  built_from: 'claims and journaled paths of the last 30 days',
};

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  for (let round = 0; round < 4; round++) {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function open(options: {claimsAnswer?: Claim[]; mapAnswer?: ClaimsMap | 'error' | 'denied'; query?: Record<string, string>} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('admin'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_launch'})], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(ClaimsMapPage);
  fixture.componentRef.setInput('owner', 'acme');
  fixture.componentRef.setInput('repo', 'eu-fee-launch');
  for (const [key, value] of Object.entries(options.query ?? {})) fixture.componentRef.setInput(key, value);
  await settle(fixture);
  const reply = options.mapAnswer ?? engineMap;
  if (reply === 'error') answer('/v1/projects/prj_launch/sources', {type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 500}, 500);
  else if (reply === 'denied') answer('/v1/projects/prj_launch/sources', {type: 'https://baton.firefly.dev/problems/forbidden', title: 'forbidden', status: 403}, 403);
  else answer('/v1/projects/prj_launch/sources', bindings);
  answer('/v1/claims', {items: options.claimsAnswer ?? claims, next_cursor: null});
  answer('/v1/projects/prj_launch/policy', {project: 'prj_launch', version: 2, document: {}, effective: {exempt_paths: [], shared_paths: [], enforcement: 'advise'}, overrides: [], created_at: '2026-12-18T09:00:00Z'});
  await settle(fixture);
  if (typeof reply === 'object') answer('/v1/projects/prj_launch/claims-map', reply);
  await settle(fixture);
  const element = fixture.nativeElement as HTMLElement;
  const items = () => [...element.querySelectorAll<HTMLElement>('[role=treeitem]')];
  const item = (id: string) => items().find((one) => one.dataset['id'] === id);
  const cards = () => [...element.querySelectorAll<HTMLElement>('section.card.src')];
  return {fixture, element, items, item, cards};
}

describe('ClaimsMapPage', () => {
  afterEach(async () => {
    http().match(() => true);
    await page.viewport(1440, 900);
  });

  it('answers with the claimed parts in their sources and who waits for what', async () => {
    const {element} = await open();
    expect(visibleText(element.querySelector('.answer'))).toBe('6 claims in 4 sources; Ben Okafor waits for 3 Fees by country');
  });

  it('shows one card per source, the source and its kind first, never a branch', async () => {
    const {cards} = await open();
    expect(cards().map((card) => visibleText(card.querySelector('header')))).toEqual([
      'Pricing SharePoint library; claims here are advisory',
      'EU fee benchmarks Research corpus, version 3',
      'acme-analytics BigQuery dataset',
      'acme/fee-engine GitHub repository',
    ]);
    expect(cards().map((card) => card.querySelector('[role=tree]')?.getAttribute('aria-label'))).toEqual(['Pricing', 'EU fee benchmarks', 'acme-analytics', 'acme/fee-engine']);
  });

  it('lists a document with its sections, each with its holders as pills and its last change', async () => {
    const {item} = await open();
    const reportId = 'src_pricing:doc:EU fee report.docx';
    expect(item(reportId)?.getAttribute('aria-expanded')).toBe('true');
    const fees = item(`${reportId}#3 Fees by country`)!;
    expect([...fees.querySelectorAll('.pill')].map((pill) => [pill.className.match(/m-\w+/)?.[0], visibleText(pill)])).toEqual([
      ['m-exclusive', 'Lea Park'],
      ['m-waiting', 'Ben waits'],
    ]);
    expect(visibleText(fees.querySelector('.end'))).toBe('10:31, Ben Okafor');
    expect(spokenText(fees.querySelector('.name')!)).toBe('3 Fees by country');
    expect(document.getElementById(fees.getAttribute('aria-describedby')!)!.textContent).toMatch(/^section of EU fee report\.docx: exclusive, advisory, Lea Park, until 10:52; Ben Okafor waits, 1st/);
    expect(visibleText(item('src_analytics:data:sales.orders')!.querySelector('.pill'))).toBe('Ben Okafor');
    expect(visibleText(item('src_benchmarks:named:question:eu-fees-de')!.querySelector('.pill'))).toBe('Ana Ruiz');
  });

  it('shows a repository’s paths with the claims over the whole of it first, and a stale holder’s lapse', async () => {
    const {cards, item} = await open();
    const engine = cards()[3];
    expect([...engine.querySelectorAll('[role=treeitem] .name .trunc')].map((name) => visibleText(name))).toEqual(['All of acme/fee-engine', 'src/', 'fees/', 'caps/']);
    expect(visibleText(item('src_engine:')!.querySelector('.pill'))).toBe('Lea Park, intent');
    expect(visibleText(item('src_engine:src/fees/caps')!.querySelector('.away-tag'))).toBe('lapses at 10:43');
  });

  it('opens a part’s claim in the sheet beside the map with Enter, and F6 moves from tree to tree and to the sheet', async () => {
    const {fixture, item, element} = await open();
    const fees = item('src_pricing:doc:EU fee report.docx#3 Fees by country')!;
    fees.focus();
    await userEvent.keyboard('{Enter}');
    await settle(fixture);
    fixture.componentRef.setInput('node', 'src_pricing:doc:EU fee report.docx#3 Fees by country');
    fixture.componentRef.setInput('claim', 'clm_fees');
    await settle(fixture);
    answer('/v1/claims/clm_fees', leaFees);
    await settle(fixture);
    answer('/v1/claims/clm_fees/queue', [benWaits]);
    answer('/v1/sessions/ses_1', {});
    answer('/v1/projects/prj_payments/policy', {effective: {enforcement: 'advise'}});
    await settle(fixture);
    const sheet = element.querySelector('dialog.sheet') as HTMLDialogElement;
    expect(sheet.open).toBe(true);
    expect(visibleText(sheet.querySelector('h2'))).toBe('3 Fees by country');
    expect(visibleText(sheet.querySelector('.sheet-head .context'))).toBe('Section of EU fee report.docx');
    fees.focus();
    await userEvent.keyboard('{F6}');
    expect(document.activeElement).toBe(item('src_benchmarks:named:question:eu-fees-de'));
    await userEvent.keyboard('{F6}{F6}{F6}');
    expect(document.activeElement).toBe(sheet.querySelector('h2'));
    await userEvent.keyboard('{F6}');
    expect(element.querySelector('section.card.src')!.contains(document.activeElement)).toBe(true);
  });

  it('shows only the parts someone waits for, and finds a part by its name', async () => {
    const waiting = await open({query: {show: 'waiting'}});
    expect(waiting.cards().map((card) => visibleText(card.querySelector('h2')))).toEqual(['Pricing']);
    expect(waiting.items().map((one) => visibleText(one.querySelector('.name .trunc')))).toEqual(['EU fee report.docx', '3 Fees by country']);
    expect(waiting.element.querySelector('nav[aria-label=Show] [aria-current=page]')?.textContent?.trim()).toBe('Someone waits');
    TestBed.resetTestingModule();
    const found = await open();
    const field = found.element.querySelector('input[type=search]') as HTMLInputElement;
    field.value = 'orders';
    field.dispatchEvent(new Event('input'));
    await settle(found.fixture);
    expect(found.cards().map((card) => visibleText(card.querySelector('h2')))).toEqual(['acme-analytics']);
    field.value = 'nothing like it';
    field.dispatchEvent(new Event('input'));
    await settle(found.fixture);
    expect(visibleText(found.element.querySelector('.sources-map > .nothing'))).toBe('No part matches “nothing like it”.');
  });

  it('says what to do when nothing is claimed, the map cannot load, or the project is not visible', async () => {
    const empty = await open({claimsAnswer: [], mapAnswer: {...engineMap, root_claims: [], nodes: []}});
    expect(visibleText(empty.element.querySelector('.answer'))).toBe('Nothing is claimed in EU fee launch right now');
    expect(visibleText(empty.element.querySelector('bt-empty h2'))).toBe('How claims get here');
    expect(empty.element.querySelector('bt-empty a')?.getAttribute('href')).toBe('/p/acme/eu-fee-launch/sources');
    TestBed.resetTestingModule();
    const failed = await open({mapAnswer: 'error'});
    expect(visibleText(failed.element.querySelector('[role=alert]'))).toContain('Claims still apply, and your agents keep working; only this view is missing.');
    TestBed.resetTestingModule();
    const denied = await open({mapAnswer: 'denied'});
    expect(visibleText(denied.element.querySelector('.answer'))).toBe('EU fee launch is visible to its team only');
  });

  it('reads well to screen readers and passes the automated checks', async () => {
    const {element} = await open();
    // A part is named by its name; its pills and its last change are visible text too, so axe's label-in-name
    // heuristic cannot apply to tree items. The name test above checks the name itself.
    await expectNoAxeViolations(element, {skip: ['label-content-name-mismatch']});
  });
});
