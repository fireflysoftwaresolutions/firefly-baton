import type {Claim, ClaimsMapNode, Source} from 'baton-ui';
import {ana, ben, claim, holder, lea} from 'baton-ui/testing';
import {
  type CardTree,
  type PartRow,
  cardOf,
  cardTree,
  entriesOf,
  homeOf,
  mapAnswer,
  missingClaims,
  nodeName,
  openForClaims,
  parentOf,
  partsFromClaims,
  partsFromPaths,
  patternCovers,
  pillsOf,
  policyNote,
  rootClaimsOf,
} from './in-use-model';

const zone = 'Europe/Madrid';
const now = new Date('2026-12-21T09:42:05Z');

const source = (id: string, kind: Source['kind'], url: string, display: string, extra: Partial<Source> = {}): Source => ({id, kind, normalized_url: url, display_url: display, ...extra});
const pricing = source('src_pricing', 'documents', 'acme.sharepoint.com/sites/pricing', 'Pricing', {provider: 'sharepoint'});
const benchmarks = source('src_benchmarks', 'corpus', 'baton://corpus/eu-fee-benchmarks', 'EU fee benchmarks', {corpus_version: 3});
const analytics = source('src_analytics', 'dataset', 'bigquery://acme-analytics/sales', 'acme-analytics', {provider: 'bigquery'});
const share = source('src_share', 'folder', 'pricing-share', 'Pricing share', {provider: 'local'});
const engine = source('src_engine', 'git', 'github.com/acme/fee-engine', 'github.com/acme/fee-engine', {provider: 'git'});
const sources = [pricing, benchmarks, analytics, share, engine];

const report = 'https://acme.sharepoint.com/sites/pricing/EU fee report.docx';
const section = (heading: string) => ({kind: 'doc_part' as const, document: 'EU fee report.docx', uri: report, part: {scheme: 'heading' as const, path: [heading], label: heading}, branches: '**'});
const leaMarket = claim({id: 'clm_market', holder: holder(lea), resource: section('2 Market size'), resource_key: 'k:market', granted_at: '2026-12-21T09:04:00Z', lease_end: {at: '2026-12-21T10:41:00Z', seconds_remaining: 3540}, queue_length: 0, enforcement: 'advisory'});
const leaFees = claim({id: 'clm_fees', holder: holder(lea), resource: section('3 Fees by country'), resource_key: 'k:fees', granted_at: '2026-12-21T09:12:00Z', lease_end: {at: '2026-12-21T10:41:00Z', seconds_remaining: 3540}, queue_length: 1, enforcement: 'advisory'});
const benWaits = claim({id: 'clm_ben_fees', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, granted_at: null, requested_at: '2026-12-21T09:31:00Z', holder: holder(ben), resource: section('3 Fees by country'), resource_key: 'k:fees'});
const benOrders = claim({id: 'clm_orders', holder: holder(ben), resource: {kind: 'dataset', dataset: {namespace: 'sales', name: 'orders'}, branches: '**'}, resource_key: 'k:orders', queue_length: 0});
const anaQuestion = claim({id: 'clm_q', holder: holder(ana), resource: {kind: 'named', named: 'question:eu-fees-de', branches: '**'}, resource_key: 'k:q', queue_length: 0});
const anaTopic = claim({id: 'clm_t', mode: 'intent', holder: holder(ana), resource: {kind: 'named', named: 'topic:interchange-caps', branches: '**'}, resource_key: 'k:t', queue_length: 0});
const deliverable = claim({id: 'clm_d', holder: holder(lea), resource: {kind: 'named', named: 'deliverable:eu-fee-report', branches: '**'}, resource_key: 'k:d', queue_length: 0});
const caraCaps = claim({id: 'clm_caps', holder: holder({id: 'mbr_cara', display_name: 'Cara Lind'}, {session: {id: 'ses_cara', host_kind: 'claude_code', started_at: '2026-12-21T08:07:00Z', state: 'stale'}}), resource: {kind: 'path', patterns: ['src/fees/caps/**'], branches: '**', source: 'github.com/acme/fee-engine'}, resource_key: 'k:caps', lease_end: {at: '2026-12-21T09:43:05Z', seconds_remaining: 60}, queue_length: 0});
const launch = [leaMarket, leaFees, benWaits, benOrders, anaQuestion, anaTopic, caraCaps];

const path = (patterns: string[]) => ({kind: 'path' as const, patterns, branches: '**', source: 'github.com/acme/payments'});
const anaApi = claim({id: 'clm_api', resource: path(['src/api/**']), resource_key: 'k:api', queue_length: 1});
const benUsers = claim({id: 'clm_wait', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, holder: holder(ben), resource: path(['src/api/users.py']), resource_key: 'k:users'});
const benShared = claim({id: 'clm_arch_ben', mode: 'shared', holder: holder(ben), resource: path(['docs/architecture.md']), resource_key: 'k:arch', queue_length: 0});
const leaShared = claim({id: 'clm_arch_lea', mode: 'shared', holder: holder(lea), resource: path(['docs/architecture.md']), resource_key: 'k:arch', queue_length: 0});
const benSql = claim({id: 'clm_sql', holder: holder(ben), resource: path(['src/**/*.sql']), resource_key: 'k:sql', queue_length: 0});
const payments = [anaApi, benUsers, benShared, leaShared, benSql];
const byId = new Map<string, Claim>(payments.map((one) => [one.id, one]));
const summary = (one: Claim) => ({claim: one.id, mode: one.mode, holder: one.holder, lease_end: one.lease_end ?? {at: '2026-12-21T10:00:00Z', seconds_remaining: 0}, queue_length: one.queue_length});
const mapNode = (nodePath: string, kind: ClaimsMapNode['kind'], children: number, claims: Claim[] = [], touched: string | null = null): ClaimsMapNode => ({path: nodePath, kind, children, claims: claims.map(summary), recently_touched_at: touched});
const nodes: ClaimsMapNode[] = [
  mapNode('src', 'dir', 3),
  mapNode('src/api', 'dir', 2, [anaApi]),
  mapNode('src/api/users.py', 'file', 0, [benUsers], '2026-12-21T09:31:00Z'),
  mapNode('src/api/refunds.py', 'file', 0, [], '2026-12-21T09:12:00Z'),
  mapNode('src/**/*.sql', 'pattern', 0, [benSql]),
  mapNode('src/generated', 'dir', 2040),
  mapNode('src/generated/model_0001.py', 'file', 0),
  mapNode('docs', 'dir', 1),
  mapNode('docs/architecture.md', 'file', 0, [benShared, leaShared]),
  mapNode('migrations', 'dir', 4),
  mapNode('uv.lock', 'file', 0, [], '2026-12-20T15:00:00Z'),
];
const noNote = () => null;

/** The rows of a tree by the visible name of each node, for short assertions. */
function rowsByName(tree: CardTree): Map<string, PartRow> {
  const named = new Map<string, PartRow>();
  const walk = (list: readonly {id: string; name: string; children?: readonly unknown[]}[]) => {
    for (const node of list) {
      named.set(node.name, tree.rows.get(node.id)!);
      walk((node.children ?? []) as {id: string; name: string; children?: readonly unknown[]}[]);
    }
  };
  walk(tree.nodes);
  return named;
}

describe('claims map model', () => {
  it('names each source as a person knows it, with its kind, and a repository by its key', () => {
    expect(cardOf(pricing)).toMatchObject({name: 'Pricing', key: false, icon: 'library-big', meta: 'SharePoint library; edits in other apps are not stopped', paths: false});
    expect(cardOf(benchmarks)).toMatchObject({name: 'EU fee benchmarks', icon: 'book-marked', meta: 'Research corpus, version 3'});
    expect(cardOf(analytics)).toMatchObject({name: 'acme-analytics', icon: 'database', meta: 'BigQuery dataset'});
    expect(cardOf(share)).toMatchObject({name: 'Pricing share', icon: 'folder-sync', meta: 'Folder; edits in other apps are not stopped', paths: true});
    expect(cardOf(engine)).toMatchObject({name: 'acme/fee-engine', key: true, icon: 'folder-git-2', meta: 'GitHub repository', paths: true});
  });

  it('puts each claim in its source: a document by its address, a table in the dataset, questions in the corpus, a path in its repository', () => {
    expect(homeOf(leaFees.resource, sources)).toBe('src_pricing');
    expect(homeOf(benOrders.resource, sources)).toBe('src_analytics');
    expect(homeOf(anaQuestion.resource, sources)).toBe('src_benchmarks');
    expect(homeOf(anaTopic.resource, sources)).toBe('src_benchmarks');
    expect(homeOf(caraCaps.resource, sources)).toBe('src_engine');
    // What no source names gets a card of its own, never a source it does not belong to.
    expect(homeOf(deliverable.resource, sources)).toBe('other:named');
    expect(homeOf({...leaFees.resource, uri: 'https://elsewhere.example/x.docx'}, [pricing, source('src_wiki', 'documents', 'wiki.example', 'Wiki')])).toBe('other:documents');
    expect(homeOf(anaApi.resource, sources)).toBe('other:paths');
  });

  it('lists every part in use flat, one row each: a section as file › part, a dataset’s partition, then named parts in words', () => {
    const partition = claim({id: 'clm_eu', mode: 'shared', holder: holder(ben), resource: {kind: 'dataset', dataset: {namespace: 'sales', name: 'orders', partition: [{key: 'region', value: 'EU'}]}, branches: '**'}, resource_key: 'k:eu', queue_length: 0});
    const parts = partsFromClaims('src_pricing', [leaFees, benWaits, leaMarket, benOrders, partition, anaTopic, anaQuestion]);
    expect(parts.map((part) => [part.within ?? null, part.name])).toEqual([
      ['EU fee report.docx', '2 Market size'],
      ['EU fee report.docx', '3 Fees by country'],
      [null, 'Dataset: sales.orders'],
      ['sales.orders', 'region=EU'],
      [null, 'Question: eu-fees-de'],
      [null, 'Topic: interchange-caps'],
    ]);
    expect(parts.every((part) => !part.children?.length)).toBe(true);
    // Screen readers and voice control hear the visible text first, then the kind (WCAG 2.5.3).
    expect(parts[0]).toMatchObject({spoken: 'EU fee report.docx › 2 Market size, section', icon: 'file-type', key: false});
    expect(parts[3]).toMatchObject({spoken: 'sales.orders › region=EU, partition'});
    expect(parts[1].claims.map((one) => one.id)).toEqual(['clm_fees', 'clm_ben_fees']);
    expect(parts[4]).toMatchObject({key: false, icon: 'circle-question-mark', phrase: 'question'});
  });

  it('names a work item lock by the item’s title, with its id as a tag, and keeps an unknown one by its id', () => {
    const lock = (item: string) => claim({id: `clm_${item}`, resource: {kind: 'item', branches: '**', item}});
    const parts = partsFromClaims('other:work', [lock('RS-iicqqrfmyp9c'), lock('T-ihu5gone0001')], new Map([['RS-iicqqrfmyp9c', 'Source review for FR fees']]));
    expect(parts.map((part) => [part.name, part.tag ?? null, part.key, part.spoken ?? null])).toEqual([
      ['Source review for FR fees', 'RS-iicqqrfmyp9c', false, 'Source review for FR fees, work item'],
      ['T-ihu5gone0001', null, true, null],
    ]);
  });

  it('draws one pill per holder, then who waits, with parked and intent named', () => {
    expect(pillsOf([leaFees, benWaits]).map((pill) => [pill.mode, pill.label])).toEqual([
      ['exclusive', 'Lea Park'],
      ['waiting', 'Ben waits'],
    ]);
    expect(pillsOf([anaTopic]).map((pill) => pill.label)).toEqual(['Ana Ruiz, intent']);
    expect(pillsOf([claim({holder: holder(ben), lease_class: 'parked', resource_key: 'k:p'})]).map((pill) => [pill.mode, pill.label])).toEqual([['parked', 'Ben Okafor, parked']]);
    expect(pillsOf([benShared, leaShared]).map((pill) => [pill.mode, pill.label])).toEqual([['shared', 'Ben and Lea']]);
  });

  it('says when each part last changed, in the reader’s time zone, and who changed it', () => {
    const tree = cardTree(partsFromClaims('src_pricing', [leaMarket, leaFees, benWaits]), 'all', '', now, zone, false);
    const rows = rowsByName(tree);
    expect(rows.get('3 Fees by country')).toMatchObject({note: null, changed: '10:31, Ben Okafor'});
    // 09:04 UTC is 10:04 in Madrid.
    expect(rows.get('2 Market size')?.changed).toBe('10:04, Lea Park');
  });

  it('describes a part for screen readers: what it is, who holds it, who waits, and its last change', () => {
    const tree = cardTree(partsFromClaims('src_pricing', [leaMarket, leaFees, benWaits]), 'all', '', now, zone, false);
    const fees = tree.nodes.find((node) => node.name === '3 Fees by country')!;
    expect(fees).toMatchObject({within: 'EU fee report.docx', spoken: 'EU fee report.docx › 3 Fees by country, section'});
    expect(fees.description).toBe('section of EU fee report.docx: exclusive, advisory, Lea Park, until 11:41; Ben Okafor waits, 1st. Last change 10:31, Ben Okafor');
  });

  // AC-465 (in part: above the fold at 1440 px, whole at 390 px): a stale holder's claim says when it lapses
  it('says when a stale holder’s claim lapses, except at a past moment', () => {
    const parts = partsFromPaths('src_engine', entriesOf([mapNode('caps', 'dir', 0, [caraCaps])], new Map([[caraCaps.id, caraCaps]])), noNote);
    expect(rowsByName(cardTree(parts, 'all', '', now, zone, false)).get('caps/')?.lapses).toBe('lapses at 10:43');
    expect(rowsByName(cardTree(parts, 'all', '', now, zone, true)).get('caps/')?.lapses).toBeNull();
    const active = {...caraCaps, holder: holder({id: 'mbr_cara', display_name: 'Cara Lind'})};
    const live = partsFromPaths('src_engine', entriesOf([mapNode('caps', 'dir', 0, [active])], new Map([[active.id, active]])), noNote);
    expect(rowsByName(cardTree(live, 'all', '', now, zone, false)).get('caps/')?.lapses).toBeNull();
    // A claim a handoff carries no longer depends on the session, so it does not lapse with it.
    const carried = {...caraCaps, carried_by: 'hof_caps'};
    const handed = partsFromPaths('src_engine', entriesOf([mapNode('caps', 'dir', 0, [carried])], new Map([[carried.id, carried]])), noNote);
    expect(rowsByName(cardTree(handed, 'all', '', now, zone, false)).get('caps/')?.lapses).toBeNull();
  });

  it('lists in Needs attention the parts someone waits for and the parts of stale holders, not a live claim nobody waits for (AC-468)', () => {
    const rajPage = claim({
      id: 'clm_page',
      holder: holder({id: 'mbr_raj', display_name: 'Raj Mehta'}),
      resource: {kind: 'path', patterns: ['src/pricing/page.tsx'], branches: '**', source: 'github.com/acme/fee-engine'},
      resource_key: 'k:page',
      queue_length: 0,
    });
    const known = new Map([caraCaps, rajPage].map((one) => [one.id, one]));
    const engineNodes = [mapNode('src', 'dir', 2), mapNode('src/fees', 'dir', 1), mapNode('src/fees/caps', 'dir', 0, [caraCaps]), mapNode('src/pricing', 'dir', 1), mapNode('src/pricing/page.tsx', 'file', 0, [rajPage])];
    const engineParts = partsFromPaths('src_engine', entriesOf(engineNodes, known), noNote);
    const attention = cardTree(engineParts, 'attention', '', now, zone, false);
    expect(attention.matchOrder).toEqual(['src_engine:src/fees/caps']);
    const rows = rowsByName(attention);
    expect(rows.get('caps/')?.lapses).toBe('lapses at 10:43');
    expect([...rows.keys()]).toEqual(['src/', 'fees/', 'caps/']);
    // A part with a wait and a stale holder is one part.
    const both = partsFromPaths('src_engine', entriesOf([mapNode('caps', 'dir', 0, [caraCaps, {...benWaits, resource: caraCaps.resource, resource_key: 'k:caps'}])], new Map([[caraCaps.id, caraCaps], [benWaits.id, {...benWaits, resource: caraCaps.resource, resource_key: 'k:caps'}]])), noNote);
    expect(cardTree(both, 'attention', '', now, zone, false).matchOrder).toEqual(['src_engine:caps']);
  });

  it('matches Find a part on a part’s path and name, never on the id of its source', () => {
    const known = new Map([caraCaps].map((one) => [one.id, one]));
    const nodes = [mapNode('src', 'dir', 1), mapNode('src/fees', 'dir', 1), mapNode('src/fees/caps', 'dir', 0, [caraCaps])];
    const parts = partsFromPaths('src_01jfb0q4z6x8n2m4k6h8g0eng1', entriesOf(nodes, known), noNote);
    const found = (words: string) => cardTree(parts, 'all', words, now, zone, false).matchOrder;
    // src_ and the source's ULID are in every part's id, so they matched every part.
    expect(found('01jf')).toEqual([]);
    expect(found('eng1')).toEqual([]);
    // The path after the source matches, whole or in part, and so does the name a row shows.
    expect(found('fees/caps')).toEqual(['src_01jfb0q4z6x8n2m4k6h8g0eng1:src/fees/caps']);
    expect(found('caps/')).toEqual(['src_01jfb0q4z6x8n2m4k6h8g0eng1:src/fees/caps']);
  });

  it('leaves out of Needs attention a claim a handoff carries, a parked claim, and at a past moment every stale holder', () => {
    const entries = (one: Claim) => partsFromPaths('src_engine', entriesOf([mapNode('caps', 'dir', 0, [one])], new Map([[one.id, one]])), noNote);
    expect(cardTree(entries({...caraCaps, carried_by: 'hof_caps'}), 'attention', '', now, zone, false).nodes).toEqual([]);
    expect(cardTree(entries({...caraCaps, lease_class: 'parked'}), 'attention', '', now, zone, false).nodes).toEqual([]);
    expect(cardTree(entries(caraCaps), 'attention', '', now, zone, true).nodes).toEqual([]);
    // The waits of that moment stay.
    expect(cardTree(partsFromClaims('src_pricing', [leaFees, benWaits]), 'attention', '', now, zone, true).nodes.map((node) => node.name)).toEqual(['3 Fees by country']);
  });

  it('keeps only the parts that need attention, or that match the words found, with the parts above them open', () => {
    const parts = partsFromClaims('src_pricing', [leaMarket, leaFees, benWaits, benOrders]);
    // Ben's wait lists its part once, with his pill; Lea's other section and Ben's live table are not listed.
    const attention = cardTree(parts, 'attention', '', now, zone, false);
    expect(attention.nodes.map((node) => node.name)).toEqual(['3 Fees by country']);
    expect(attention.matchOrder).toEqual(['src_pricing:doc:EU fee report.docx#3 Fees by country']);
    expect(rowsByName(attention).get('3 Fees by country')?.pills.map((pill) => pill.label)).toEqual(['Lea Park', 'Ben waits']);
    const found = cardTree(parts, 'all', 'ORDERS', now, zone, false);
    expect(found.nodes.map((node) => node.name)).toEqual(['Dataset: sales.orders']);
    // Finding a part also finds it by its file.
    expect(cardTree(parts, 'all', 'fee report', now, zone, false).nodes.map((node) => node.name)).toEqual(['2 Market size', '3 Fees by country']);
    expect(cardTree(parts, 'all', 'nothing like it', now, zone, false).nodes).toEqual([]);
  });

  it('builds a repository’s paths: folders, then files, then patterns; loads closed folders later and offers the rest of a long one', () => {
    const parts = partsFromPaths('src_payments', entriesOf(nodes, byId), (one) => policyNote(one, ['uv.lock'], []));
    const tree = cardTree(parts, 'all', '', now, zone, false);
    expect(tree.nodes.map((node) => node.name)).toEqual(['docs/', 'migrations/', 'src/', 'uv.lock']);
    const src = tree.nodes[2];
    expect(src.children?.map((node) => node.name)).toEqual(['api/', 'generated/', '**/*.sql']);
    expect(src.children?.[2]).toMatchObject({tag: 'pattern', icon: 'list-filter'});
    expect(tree.nodes[1]).toMatchObject({hasChildren: true, children: undefined});
    expect(src.children?.[1].more).toBe(2039);
    const rows = rowsByName(tree);
    expect(rows.get('uv.lock')?.note).toBe('Exempt: never claimed automatically');
    expect(rows.get('refunds.py')?.note).toBe('Not claimed');
    // Held claims count; Ben's request for users.py waits, so it is not a claim yet.
    expect(rows.get('src/')?.note).toBe('2 claims below');
    expect([...tree.open].sort()).toEqual(['src_payments:docs', 'src_payments:src', 'src_payments:src/api']);
    expect(rowsByName(tree).get('architecture.md')?.claims.map((one) => one.id)).toEqual(['clm_arch_ben', 'clm_arch_lea']);
  });

  it('shows the claims over the whole source first, above its paths (D188)', () => {
    const whole = claim({id: 'clm_whole', holder: holder(lea), resource: {kind: 'path', patterns: ['**'], branches: '**', source: 'github.com/acme/fee-engine'}, resource_key: 'k:whole', queue_length: 0});
    const known = new Map([[whole.id, whole], [caraCaps.id, caraCaps]]);
    const root = rootClaimsOf([summary(whole)], known);
    expect(missingClaims([], known, [summary(claim({id: 'clm_unread'}))])).toEqual(['clm_unread']);
    const parts = partsFromPaths('src_engine', entriesOf([mapNode('src', 'dir', 0, [caraCaps])], known), noNote, root, 'acme/fee-engine');
    const tree = cardTree(parts, 'all', '', now, zone, false);
    expect(tree.nodes.map((node) => node.name)).toEqual(['All of acme/fee-engine', 'src/']);
    expect(tree.rows.get('src_engine:')?.pills.map((pill) => pill.label)).toEqual(['Lea Park']);
    expect(tree.nodes[0].description).toMatch(/^the whole source: exclusive, Lea Park/);
  });

  it('answers with the claimed parts and their sources, a shared resource once, and who waits for what', () => {
    expect(mapAnswer(launch, sources.map(cardOf), sources, 'EU fee launch')).toBe('Ben waits for 3 Fees by country');
    const repo = [cardOf(source('src_payments', 'git', 'github.com/acme/payments', 'github.com/acme/payments'))];
    const repoSources = [source('src_payments', 'git', 'github.com/acme/payments', 'github.com/acme/payments')];
    expect(mapAnswer(payments, repo, repoSources, 'Payments')).toBe('Ben waits for src/api/users.py');
    expect(mapAnswer([benShared, leaShared], repo, repoSources, 'Payments')).toBe('1 thing in use in acme/payments; nobody waits');
    expect(mapAnswer([], repo, repoSources, 'Payments')).toBe('Nothing is in use in Payments right now');
  });

  // AC-465 (in part: above the fold at 1440 px, whole at 390 px): the claims map leads with the claim that lapses first
  it('puts what needs the reader first: the stale holder that lapses first, without its path, then the first wait, and no count, now only (D928)', () => {
    expect(mapAnswer(launch, sources.map(cardOf), sources, 'EU fee launch', {now, zone})).toBe('Cara’s claim lapses at 10:43; Ben waits for 3 Fees by country');
    // A claim a handoff carries follows the handoff, not the heartbeats; a past moment shows no lapse.
    const carried = launch.map((one) => (one.id === caraCaps.id ? {...one, carried_by: 'hof_caps'} : one));
    expect(mapAnswer(carried, sources.map(cardOf), sources, 'EU fee launch', {now, zone})).toBe('Ben waits for 3 Fees by country');
    expect(mapAnswer(launch, sources.map(cardOf), sources, 'EU fee launch', null)).toBe('Ben waits for 3 Fees by country');
  });

  // AC-372 (in part: the tab's badge, In use 6, is read on the page at the fixture's moment, not in this world)
  it('counts each part held once and never a wait, and names the wait instead of the count while someone waits (D928)', () => {
    const web = source('src_web', 'git', 'github.com/acme/web', 'github.com/acme/web', {provider: 'git'});
    const study = [pricing, benchmarks, analytics, web];
    const pricingReport = 'https://acme.sharepoint.com/sites/pricing/EU pricing report.docx';
    const sizing = (country: string) => ({kind: 'doc_part' as const, document: 'EU pricing report', uri: pricingReport, part: {scheme: 'heading' as const, path: ['Market sizing', country], label: `Market sizing/${country}`}, branches: '**'});
    const france = claim({id: 'clm_fr', holder: holder(lea), resource: sizing('France'), resource_key: 'k:fr', queue_length: 0});
    const germany = claim({id: 'clm_de', holder: holder(lea), resource: sizing('Germany'), resource_key: 'k:de', queue_length: 1});
    const caraWaits = claim({id: 'clm_cara_de', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, granted_at: null, holder: holder({id: 'mbr_cara', display_name: 'Cara Lind'}), resource: sizing('Germany'), resource_key: 'k:de'});
    const topic = {kind: 'named' as const, named: 'topic:interchange-caps', branches: '**'};
    const anaShares = claim({id: 'clm_t_ana', mode: 'shared', holder: holder(ana), resource: topic, resource_key: 'k:t', queue_length: 0});
    const benShares = claim({id: 'clm_t_ben', mode: 'shared', holder: holder(ben), resource: topic, resource_key: 'k:t', queue_length: 0});
    const webPage = claim({id: 'clm_page', holder: holder(ben), resource: {kind: 'path', patterns: ['src/pricing/page.tsx'], branches: '**', source: 'github.com/acme/web'}, resource_key: 'k:page', queue_length: 0});
    const held = [france, germany, anaQuestion, anaShares, benShares, benOrders, webPage];
    expect(mapAnswer([...held, caraWaits], study.map(cardOf), study, 'Market study EU', {now, zone})).toBe('Cara waits for Market sizing/Germany');
    // Cara's wait ends with no grant: the count comes back, each part once whatever its number of holders.
    expect(mapAnswer(held, study.map(cardOf), study, 'Market study EU', {now, zone})).toBe('6 things in use in 4 sources; nobody waits');
  });

  it('names the first stuck claim by its holder and how many more lapse, and no count', () => {
    const stale = (id: string, minutes: number) =>
      claim({...caraCaps, id, resource: {...caraCaps.resource, patterns: [`src/fees/${id}/**`]}, resource_key: `k:${id}`, lease_end: {at: new Date(now.getTime() + minutes * 60_000).toISOString(), seconds_remaining: minutes * 60}});
    const calm = [leaMarket, benOrders, caraCaps, stale('nl', 5), stale('de', 9)];
    expect(mapAnswer(calm, sources.map(cardOf), sources, 'EU fee launch', {now, zone})).toBe('Cara’s claim lapses at 10:43, and 2 more lapse');
    expect(mapAnswer([leaMarket, caraCaps, stale('nl', 5)], sources.map(cardOf), sources, 'EU fee launch', {now, zone})).toBe('Cara’s claim lapses at 10:43, and 1 more lapses');
  });

  it('names a claim on a whole watched folder by the folder, in its part and in who waits for it', () => {
    const folder = {id: 'src_share', kind: 'folder', name: 'Pricing share'} as const;
    const whole = {kind: 'path' as const, patterns: [], branches: '**', source: 'src_share'};
    const anaDrafts = claim({id: 'clm_drafts', resource: whole, source: folder, resource_key: 'k:drafts', queue_length: 1});
    const benAsks = claim({id: 'clm_drafts_ben', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, holder: holder(ben), resource: whole, source: folder, resource_key: 'k:drafts'});
    expect(partsFromClaims('other:paths', [anaDrafts])).toMatchObject([{name: 'the whole folder', icon: 'folder-sync', phrase: 'in the folder Pricing share'}]);
    expect(mapAnswer([anaDrafts, benAsks], [cardOf(share)], [share], 'EU fee launch')).toBe('Ben waits for the whole folder');
    expect(mapAnswer([anaDrafts], [cardOf(share)], [share], 'EU fee launch')).toBe('1 thing in use in Pricing share; nobody waits');
  });

  it('says which claims are parked for whose next session after the stuck claim and the first wait, or after the count', () => {
    const parked = (id: string, key: string) => claim({id, lease_class: 'parked', holder: holder(lea, {session: null}), resource: path([`docs/${key}.md`]), resource_key: key, queue_length: 0});
    const repoSources = [source('src_payments', 'git', 'github.com/acme/payments', 'github.com/acme/payments')];
    expect(mapAnswer([parked('p1', 'k1'), parked('p2', 'k2'), anaApi, benUsers], repoSources.map(cardOf), repoSources, 'Payments')).toBe(
      'Ben waits for src/api/users.py; 2 are parked for Lea Park until their next session',
    );
    expect(mapAnswer([...launch, parked('p1', 'k1')], sources.map(cardOf), sources, 'EU fee launch', {now, zone})).toBe(
      'Cara’s claim lapses at 10:43; Ben waits for 3 Fees by country; 1 is parked for Lea Park until their next session',
    );
    expect(mapAnswer([parked('p1', 'k1')], repoSources.map(cardOf), repoSources, 'Payments')).toBe('1 thing in use in acme/payments; nobody waits; 1 is parked for Lea Park until their next session');
  });

  it('puts a pattern under its deepest literal directory and names paths as rows show them', () => {
    expect(parentOf('src/api/users.py', 'file')).toBe('src/api');
    expect(parentOf('src/**/*.sql', 'pattern')).toBe('src');
    expect(nodeName('src/api', 'dir')).toBe('api/');
    expect(nodeName('src/**/*.sql', 'pattern')).toBe('**/*.sql');
    expect(nodeName('docs/architecture.md', 'file')).toBe('architecture.md');
  });

  it('joins the map’s claim summaries with the full claims, and lists the ones it lacks', () => {
    const entries = entriesOf(nodes, byId);
    expect(entries.get('docs/architecture.md')?.claims.map((one) => one.id)).toEqual(['clm_arch_ben', 'clm_arch_lea']);
    expect(missingClaims([mapNode('x', 'file', 0, [claim({id: 'clm_other'})])], byId)).toEqual(['clm_other']);
  });

  it('notes exempt and shared-by-default paths from the policy', () => {
    const exempt = ['uv.lock', 'package-lock.json', '**/dist/**'];
    expect(policyNote('uv.lock', exempt, ['CHANGELOG.md'])).toBe('Exempt: never claimed automatically');
    expect(policyNote('web/dist/app.js', exempt, [])).toBe('Exempt: never claimed automatically');
    expect(policyNote('CHANGELOG.md', exempt, ['CHANGELOG.md'])).toBe('Shared by default');
    expect(policyNote('src/api/users.py', exempt, ['CHANGELOG.md'])).toBeNull();
  });

  it('matches policy patterns as globs: * within a folder, ** across folders, a bare name anywhere', () => {
    expect(patternCovers('src/*.py', 'src/app.py')).toBe(true);
    expect(patternCovers('src/*.py', 'src/api/app.py')).toBe(false);
    expect(patternCovers('src/**', 'src/api/app.py')).toBe(true);
    expect(patternCovers('uv.lock', 'tools/uv.lock')).toBe(true);
    expect(patternCovers('a+b(1).py', 'a+b(1).py')).toBe(true);
    expect(patternCovers('a+b(1).py', 'aab1.py')).toBe(false);
  });

  it('answers at once for a pattern that would make a regular expression backtrack', () => {
    const started = performance.now();
    expect(patternCovers('**a**a**a**a**a**a**a**a**a**a**b', 'a'.repeat(2000))).toBe(false);
    expect(performance.now() - started).toBeLessThan(500);
  });

  it('opens the directories that have claims below them', () => {
    expect([...openForClaims(entriesOf(nodes, byId))].sort()).toEqual(['docs', 'src', 'src/api']);
  });
});
