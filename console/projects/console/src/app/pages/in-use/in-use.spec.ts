import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {page, userEvent} from 'vitest/browser';
import type {Claim, ClaimsMap, ClaimsMapNode, SourceBinding} from 'baton-ui';
import {ana, ben, claim, expectNoAxeViolations, holder, lea, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {InUsePage} from './in-use';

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
// AC-468: Raj's claim is live, and nobody waits for it.
const rajPage = claim({id: 'clm_page', holder: holder({id: 'mbr_raj', display_name: 'Raj Mehta'}), resource: {kind: 'path', patterns: ['src/pricing/page.tsx'], branches: '**', source: engineSource}, resource_key: 'k:page', queue_length: 0});
// Nobody waits, and every holder's session is live.
const calm = [leaMarket, {...leaFees, queue_length: 0}, benOrders, anaQuestion, {...caraCaps, holder: holder({id: 'mbr_cara', display_name: 'Cara Lind'})}, raviWhole];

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
const engineWithRaj: ClaimsMap = {
  ...engineMap,
  nodes: [node('src', 'dir', 2), node('src/fees', 'dir', 1), node('src/fees/caps', 'dir', 0, [caraCaps]), node('src/pricing', 'dir', 1), node('src/pricing/page.tsx', 'file', 0, [rajPage])],
};

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  for (let round = 0; round < 4; round++) {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function open(options: {claimsAnswer?: Claim[]; mapAnswer?: ClaimsMap | 'error' | 'denied'; query?: Record<string, string>; across?: boolean; asOf?: string; items?: Record<string, string>} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders([{path: '**', children: []}])});
  if (options.asOf) await TestBed.inject(Router).navigateByUrl(`/projects/acme/eu-fee-launch/live/in-use?as_of=${options.asOf}`);
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('admin'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  const others = options.across ? [project('acme/fee-pricing-study', 'Fee pricing study'), project('acme/payments', 'Payments')] : [];
  answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_launch'}), ...others], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(InUsePage);
  if (!options.across) {
    fixture.componentRef.setInput('org', 'acme');
    fixture.componentRef.setInput('project', 'eu-fee-launch');
  }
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
  for (const [itemId, title] of Object.entries(options.items ?? {})) answer(`/v1/items/${itemId}`, {id: itemId, title});
  await settle(fixture);
  const element = fixture.nativeElement as HTMLElement;
  const items = () => [...element.querySelectorAll<HTMLElement>('[role=treeitem]')];
  const item = (id: string) => items().find((one) => one.dataset['id'] === id);
  const cards = () => [...element.querySelectorAll<HTMLElement>('section.card.src')];
  return {fixture, element, items, item, cards};
}

describe('InUsePage', () => {
  afterEach(async () => {
    http().match(() => true);
    await page.viewport(1440, 900);
  });

  // AC-465 (in part: above the fold at 1440 px, whole at 390 px): the page answers who holds and who waits
  it('answers with the claimed parts in their sources, who waits for what, and the claim that lapses', async () => {
    const {element} = await open();
    expect(visibleText(element.querySelector('.answer'))).toBe('Cara’s claim lapses at 10:43; Ben waits for 3 Fees by country');
  });

  // AC-353: In use counts what people hold and names it in plain words (with the shell's connection status test)
  it('counts three things in use in its tab and names each in plain words, only the path in the code face', async () => {
    const pricingReport = 'https://acme.sharepoint.com/sites/pricing/EU pricing report';
    const benFrance = claim({
      id: 'clm_france',
      holder: holder(ben),
      resource: {kind: 'doc_part', document: 'EU pricing report', uri: pricingReport, part: {scheme: 'heading', path: ['Market sizing', 'France'], label: 'Market sizing/France'}, branches: '**'},
      resource_key: 'k:france',
      queue_length: 0,
    });
    const rajOnly: ClaimsMap = {...engineMap, root_claims: [], nodes: [node('src', 'dir', 1), node('src/pricing', 'dir', 1), node('src/pricing/page.tsx', 'file', 0, [rajPage])]};
    const {element, item} = await open({claimsAnswer: [anaQuestion, benFrance, rajPage], mapAnswer: rajOnly});
    expect(visibleText(element.querySelector('bt-live-tabs a[aria-current="page"]'))).toBe('In use 3');
    const held = ['src_pricing:doc:EU pricing report#Market sizing/France', 'src_benchmarks:named:question:eu-fees-de', 'src_engine:src/pricing/page.tsx'].map((id) => item(id)!);
    expect(held.map((row) => visibleText(row.querySelector('.pill')))).toEqual(['Ben Okafor', 'Ana Ruiz', 'Raj Mehta']);
    const words = held.map((row) => row.querySelector<HTMLElement>('.name .trunc')!);
    expect(words.map((name) => visibleText(name))).toEqual(['EU pricing report › Market sizing/France', 'Question: eu-fees-de', 'page.tsx']);
    expect(words.map((name) => name.classList.contains('key'))).toEqual([false, false, true]);
    expect(words.map((name) => getComputedStyle(name).fontFamily === getComputedStyle(words[2]).fontFamily)).toEqual([false, false, true]);
    // The path's row sits under its folders, so it reads src/ › pricing/ › page.tsx down the tree.
    const engine = element.querySelector<HTMLElement>('[role=tree][aria-label="acme/fee-engine"]')!;
    expect([...engine.querySelectorAll('[role=treeitem] .name .trunc')].map((name) => visibleText(name))).toEqual(['src/', 'pricing/', 'page.tsx']);
  });

  it('names a locked work item by its title, its id as a tag, under Work items and activities', async () => {
    const lock = claim({id: 'clm_lock_rs', resource: {kind: 'item', branches: '**', item: 'RS-iicqqrfmyp9c'}, resource_key: 'item:RS-iicqqrfmyp9c', queue_length: 0});
    const {cards} = await open({claimsAnswer: [...claims, lock], items: {'RS-iicqqrfmyp9c': 'Source review for FR fees'}});
    const work = cards().find((card) => visibleText(card.querySelector('h2')) === 'Work items and activities')!;
    const row = work.querySelector<HTMLElement>('[role=treeitem]')!;
    expect(visibleText(row.querySelector('.name'))).toContain('Source review for FR fees');
    expect(visibleText(row.querySelector('.chip.neutral'))).toBe('RS-iicqqrfmyp9c');
  });

  it('shows one card per source, the source and its kind first, never a branch', async () => {
    const {cards} = await open();
    expect(cards().map((card) => visibleText(card.querySelector('header')))).toEqual([
      'Pricing SharePoint library; edits in other apps are not stopped',
      'EU fee benchmarks Research corpus, version 3',
      'acme-analytics BigQuery dataset',
      'acme/fee-engine GitHub repository',
    ]);
    expect(cards().map((card) => card.querySelector('[role=tree]')?.getAttribute('aria-label'))).toEqual(['Pricing', 'EU fee benchmarks', 'acme-analytics', 'acme/fee-engine']);
  });

  // AC-74: each part in use shows its holders, mode, lease and queue without a file list (with the server's claims map test)
  it('lists each part in use as one flat row, file › part, with its holders as pills and its last change', async () => {
    const {item} = await open();
    const reportId = 'src_pricing:doc:EU fee report.docx';
    // Flat rows: no row for the document itself, no "claims below" (console.md, In use).
    expect(item(reportId)).toBeUndefined();
    const fees = item(`${reportId}#3 Fees by country`)!;
    expect(fees.getAttribute('aria-expanded')).toBeNull();
    expect(visibleText(fees.querySelector('.name .trunc'))).toBe('EU fee report.docx › 3 Fees by country');
    // Screen readers hear the part, then its file.
    expect(fees.getAttribute('aria-label')).toBe('EU fee report.docx › 3 Fees by country, section');
    expect([...fees.querySelectorAll('.pill')].map((pill) => [pill.className.match(/m-\w+/)?.[0], visibleText(pill)])).toEqual([
      ['m-exclusive', 'Lea Park'],
      ['m-waiting', 'Ben waits'],
    ]);
    expect(visibleText(fees.querySelector('.end'))).toBe('10:31, Ben Okafor');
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

  it('lists in Needs attention Ben’s wait and Cara’s stale claim with when it lapses, not Raj’s live claim (AC-468)', async () => {
    const all = await open({claimsAnswer: [...claims, rajPage], mapAnswer: engineWithRaj});
    const views = () => [...all.element.querySelectorAll('nav[aria-label=Show] a')];
    // Its count is the parts it lists, as the tabs show theirs; its name says what the count counts.
    expect(views().map((view) => visibleText(view))).toEqual(['All parts', 'Needs attention 2']);
    await expect.element(page.elementLocator(all.element).getByRole('link', {name: 'Needs attention, 2 parts', exact: true})).toBeInTheDocument();
    TestBed.resetTestingModule();
    const {element, cards, items, item} = await open({claimsAnswer: [...claims, rajPage], mapAnswer: engineWithRaj, query: {show: 'attention'}});
    expect(visibleText(element.querySelector('nav[aria-label=Show] [aria-current=page]'))).toBe('Needs attention 2');
    expect(cards().map((card) => visibleText(card.querySelector('h2')))).toEqual(['Pricing', 'acme/fee-engine']);
    expect(items().map((one) => visibleText(one.querySelector('.name .trunc')))).toEqual(['EU fee report.docx › 3 Fees by country', 'src/', 'fees/', 'caps/']);
    expect(visibleText(item('src_pricing:doc:EU fee report.docx#3 Fees by country')!.querySelector('.pill.m-waiting'))).toBe('Ben waits');
    expect(visibleText(item('src_engine:src/fees/caps')!.querySelector('.away-tag'))).toBe('lapses at 10:43');
    expect(item('src_engine:src/pricing/page.tsx')).toBeUndefined();
    expect(item('src_engine:src/pricing')).toBeUndefined();
    await expectNoAxeViolations(element, {skip: ['label-content-name-mismatch']});
  });

  it('says nothing needs attention once nobody waits and every holder’s session is live, and finds nothing there by name', async () => {
    const {fixture, element, cards} = await open({claimsAnswer: calm, query: {show: 'attention'}});
    expect(visibleText(element.querySelector('.answer'))).toBe('6 things in use in 4 sources; nobody waits');
    // No count when nothing needs attention.
    expect(visibleText(element.querySelector('nav[aria-label=Show] [aria-current=page]'))).toBe('Needs attention');
    expect(cards()).toEqual([]);
    const said = element.querySelector('.sources-map > .nothing')!;
    expect(visibleText(said)).toBe('Nothing needs attention: nobody waits, and every holder’s session is live. Show all parts');
    expect(said.querySelector('a') && visibleText(said.querySelector('a'))).toBe('Show all parts');
    const field = element.querySelector('input[type=search]') as HTMLInputElement;
    field.value = 'caps';
    field.dispatchEvent(new Event('input'));
    await settle(fixture);
    expect(visibleText(element.querySelector('.sources-map > .nothing'))).toBe('No part that needs attention matches “caps”.');
  });

  it('at a past moment, lists only the waits of that moment, and says when nobody waited', async () => {
    const then = await open({query: {show: 'attention'}, asOf: '2026-12-21T09:05:00Z'});
    expect(visibleText(then.element.querySelector('.answer'))).toBe('At 10:05: Ben waits for 3 Fees by country');
    expect(then.cards().map((card) => visibleText(card.querySelector('h2')))).toEqual(['Pricing']);
    expect(visibleText(then.element.querySelector('nav[aria-label=Show] [aria-current=page]'))).toBe('Needs attention 1');
    TestBed.resetTestingModule();
    const nobody = await open({claimsAnswer: [leaMarket, benOrders, caraCaps, raviWhole], query: {show: 'attention'}, asOf: '2026-12-21T09:05:00Z'});
    expect(visibleText(nobody.element.querySelector('.sources-map > .nothing'))).toBe('Nobody waited for any part as of 10:05.');
  });

  it('reads a view the address does not know as All parts, where Find a part finds a part by its name', async () => {
    const found = await open({query: {show: 'waiting'}});
    expect(found.cards().length).toBe(4);
    expect(visibleText(found.element.querySelector('nav[aria-label=Show] [aria-current=page]'))).toBe('All parts');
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
    expect(visibleText(empty.element.querySelector('.answer'))).toBe('Nothing is in use in EU fee launch right now');
    expect(visibleText(empty.element.querySelector('bt-empty h2'))).toBe('How parts get here');
    expect(empty.element.querySelector('bt-empty a')?.getAttribute('href')).toBe('/projects/acme/eu-fee-launch/settings/sources');
    TestBed.resetTestingModule();
    const failed = await open({mapAnswer: 'error'});
    expect(visibleText(failed.element.querySelector('[role=alert]'))).toContain('Claims still apply, and your agents keep working; only this view is missing.');
    TestBed.resetTestingModule();
    const denied = await open({mapAnswer: 'denied'});
    expect(visibleText(denied.element.querySelector('.answer'))).toBe('EU fee launch is visible to its team only');
  });

  it('across projects, says to choose one, and its line is not a busy status', async () => {
    const {element} = await open({across: true});
    const line = element.querySelector('.answer')!;
    expect(visibleText(line)).toBe('Choose a project to see what is in use');
    expect(line.getAttribute('role')).toBeNull();
    expect(visibleText(element.querySelector('#in-use-across'))).toBe('In use reads one project at a time');
    // Its project links are far enough apart for a finger (WCAG 2.5.8): 24 px from one center to the next.
    const centers = [...element.querySelectorAll('#in-use-across ~ ul a')].map((link) => {
      const box = link.getBoundingClientRect();
      return box.top + box.height / 2;
    });
    expect(centers.length).toBe(3);
    expect(centers.slice(1).map((center, index) => center - centers[index] >= 24)).toEqual([true, true]);
    await expectNoAxeViolations(element);
  });

  it('reads well to screen readers and passes the automated checks', async () => {
    const {element} = await open();
    // A part is named by its name; its pills and its last change are visible text too, so axe's label-in-name
    // heuristic cannot apply to tree items. The name test above checks the name itself.
    await expectNoAxeViolations(element, {skip: ['label-content-name-mismatch']});
  });
});
