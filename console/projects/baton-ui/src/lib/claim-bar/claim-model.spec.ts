import {claim} from '../../../testing';
import {claimInSentence, claimPattern, claimsInSentence} from './claim-model';

describe('what a claim covers, in a sentence', () => {
  it('names a document part, then the document it is in, where a pill puts the document first', () => {
    const part = (resource: Partial<ReturnType<typeof claim>['resource']>, path = ['3 Fees by country']) => claim({resource: {kind: 'doc_part', branches: '**', part: {scheme: 'heading', path}, ...resource}});
    expect(claimInSentence(part({uri: 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx'}))).toBe('3 Fees by country in EU fee report.docx');
    expect(claimInSentence(part({document: 'EU fee study.docx'}, ['Market sizing', 'Europe']))).toBe('Market sizing/Europe in EU fee study.docx');
    expect(claimInSentence(part({document: 'sharepoint:pricing/EU-fee-report.docx'}))).toBe('3 Fees by country in EU-fee-report.docx');
    // A part with no document to name stays its own name.
    expect(claimInSentence(part({}))).toBe('3 Fees by country');
  });

  it('names a partition, then the dataset it is in', () => {
    const dataset = (partition: {key: string; value: string}[]) => claim({resource: {kind: 'dataset', branches: '**', dataset: {namespace: 'sales', name: 'orders', partition}}});
    expect(claimInSentence(dataset([{key: 'region', value: 'eu'}]))).toBe('region=eu in sales.orders');
    expect(claimInSentence(dataset([{key: 'region', value: 'eu'}, {key: 'date', value: '2026-12-01'}]))).toBe('region=eu, date=2026-12-01 in sales.orders');
    expect(claimInSentence(dataset([]))).toBe('Dataset: sales.orders');
  });

  it('names every claim that is not a part as its pill does', () => {
    const share = {id: 'src_share', kind: 'folder', name: 'Pricing share'} as const;
    expect(claimInSentence(claim({resource: {kind: 'doc', branches: '**', uri: 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx'}}))).toBe('EU fee report.docx');
    expect(claimInSentence(claim({resource: {kind: 'named', branches: '**', named: 'question:eu-fees-de'}}))).toBe('Question: eu-fees-de');
    expect(claimInSentence(claim({resource: {kind: 'path', patterns: ['drafts/**'], branches: '**', source: 'src_share'}, source: share}))).toBe('drafts/**');
    expect(claimInSentence(claim({resource: {kind: 'path', patterns: ['src/api/**'], branches: '**'}}))).toBe('src/api/**');
  });
});

describe('several claims in one sentence', () => {
  const report = 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx';
  const section = (title: string, uri = report, scheme: 'heading' | 'slide' = 'heading') =>
    claim({resource: {kind: 'doc_part', branches: '**', uri, part: scheme === 'heading' ? {scheme, path: [title]} : {scheme, label: title}}});
  const checklist = claim({resource: {kind: 'doc', branches: '**', uri: 'https://acme.sharepoint.com/sites/pricing/Launch%20checklist.docx'}});
  const question = claim({resource: {kind: 'named', branches: '**', named: 'question:eu-fees-de'}});
  const partition = (value: string) => claim({resource: {kind: 'dataset', branches: '**', dataset: {namespace: 'sales', name: 'orders', partition: [{key: 'region', value}]}}});

  it('groups the parts of one document under it, in its first part’s place, with a comma before the list’s last and', () => {
    expect(claimsInSentence([section('2 Market size'), checklist, section('3 Fees by country')])).toBe('2 Market size and 3 Fees by country in EU fee report.docx, and Launch checklist.docx');
    expect(claimsInSentence([checklist, section('2 Market size'), section('3 Fees by country')])).toBe('Launch checklist.docx, and 2 Market size and 3 Fees by country in EU fee report.docx');
    expect(claimsInSentence([section('2 Market size'), section('3 Fees by country'), checklist, question])).toBe(
      '2 Market size and 3 Fees by country in EU fee report.docx, Launch checklist.docx, and Question: eu-fees-de',
    );
  });

  it('joins a list without a group of its own as usual, a lone part in its document', () => {
    expect(claimsInSentence([section('3 Fees by country'), checklist, question])).toBe('3 Fees by country in EU fee report.docx, Launch checklist.docx and Question: eu-fees-de');
    expect(claimsInSentence([question])).toBe('Question: eu-fees-de');
    expect(claimsInSentence([])).toBe('');
  });

  it('names 3 parts of one document, and past 3 the first 2 with the rest counted by their kind', () => {
    const [two, three, four, five, six] = ['2 Market size', '3 Fees by country', '4 Recommendation', '5 Risks', '6 Sources'].map((title) => section(title));
    expect(claimsInSentence([two, three, four])).toBe('2 Market size, 3 Fees by country and 4 Recommendation in EU fee report.docx');
    expect(claimsInSentence([two, three, four, five])).toBe('2 Market size, 3 Fees by country and 2 more sections in EU fee report.docx');
    expect(claimsInSentence([two, three, four, five, six, checklist])).toBe('2 Market size, 3 Fees by country and 3 more sections in EU fee report.docx, and Launch checklist.docx');
    const deck = 'https://acme.sharepoint.com/sites/pricing/Launch%20deck.pptx';
    expect(claimsInSentence([section('Title', deck, 'slide'), section('Pricing', deck, 'slide'), section('Close', deck, 'slide'), section('Q and A', deck, 'slide')])).toBe(
      'Title, Pricing and 2 more slides in Launch deck.pptx',
    );
    expect(claimsInSentence([section('Title', deck, 'slide'), section('Pricing', deck, 'slide'), section('Agenda', deck), section('Close', deck, 'slide')])).toBe(
      'Title, Pricing and 2 more parts in Launch deck.pptx',
    );
  });

  it('groups the partitions of one dataset under it, and keeps two documents of one name apart', () => {
    expect(claimsInSentence([partition('eu'), partition('us')])).toBe('region=eu and region=us in sales.orders');
    expect(claimsInSentence(['eu', 'us', 'apac', 'latam'].map(partition))).toBe('region=eu, region=us and 2 more partitions in sales.orders');
    const notes = (site: string, title: string) => section(title, `https://acme.sharepoint.com/sites/${site}/Notes.docx`);
    expect(claimsInSentence([notes('pricing', 'Intro'), notes('legal', 'Terms')])).toBe('Intro in Notes.docx and Terms in Notes.docx');
  });
});

describe('what a claim covers, in words', () => {
  it('names a document part after its document’s name, never by its address or provider id (D266)', () => {
    const part = (resource: Partial<ReturnType<typeof claim>['resource']>) => claim({resource: {kind: 'doc_part', branches: '**', part: {scheme: 'heading', path: ['3 Fees by country']}, ...resource}});
    expect(claimPattern(part({uri: 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx'}))).toBe('EU fee report.docx › 3 Fees by country');
    expect(claimPattern(part({document: 'rollout.docx'}))).toBe('rollout.docx › 3 Fees by country');
    expect(claimPattern(claim({resource: {kind: 'doc_part', branches: '**', document: 'EU fee study.docx', part: {scheme: 'heading', path: ['Market sizing', 'Europe']}}}))).toBe('EU fee study.docx › Market sizing/Europe');
    expect(claimPattern(claim({resource: {kind: 'doc', branches: '**', uri: 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx'}}))).toBe('EU fee report.docx');
  });

  it('names a document by the last part of its provider id when the claim carries no address', () => {
    const part = (document: string) => claim({resource: {kind: 'doc_part', branches: '**', document, part: {scheme: 'heading', path: ['2 Market size']}}});
    expect(claimPattern(part('sharepoint:pricing/EU-fee-report.docx'))).toBe('EU-fee-report.docx › 2 Market size');
    expect(claimPattern(part('gdrive:EU%20fee%20study.docx'))).toBe('EU fee study.docx › 2 Market size');
    expect(claimPattern(part('rollout.docx'))).toBe('rollout.docx › 2 Market size');
  });

  it('names a question, a topic or a deliverable by its kind in words, then its key, as Live does (D266)', () => {
    expect(claimPattern(claim({resource: {kind: 'named', branches: '**', named: 'question:eu-fees-de'}}))).toBe('Question: eu-fees-de');
    expect(claimPattern(claim({resource: {kind: 'named', branches: '**', named: 'topic:interchange-caps'}}))).toBe('Topic: interchange-caps');
  });

  it('names a dataset and a partition with their kind in words', () => {
    const dataset = (partition: {key: string; value: string}[]) => claim({resource: {kind: 'dataset', branches: '**', dataset: {namespace: 'sales', name: 'orders', partition}}});
    expect(claimPattern(dataset([]))).toBe('Dataset: sales.orders');
    expect(claimPattern(dataset([{key: 'region', value: 'eu'}]))).toBe('Partition: sales.orders › region=eu');
  });

  it('names a claim on a whole watched folder as the whole folder', () => {
    const share = {id: 'src_share', kind: 'folder', name: 'Pricing share'} as const;
    expect(claimPattern(claim({resource: {kind: 'path', patterns: [], branches: '**', source: 'src_share'}, source: share}))).toBe('the whole folder');
    expect(claimPattern(claim({resource: {kind: 'path', patterns: ['drafts/**'], branches: '**', source: 'src_share'}, source: share}))).toBe('drafts/**');
  });

  it('keeps the whole repository for a claim on a whole git source', () => {
    const payments = {id: 'src_payments', kind: 'git', name: 'github.com/acme/payments'} as const;
    expect(claimPattern(claim({resource: {kind: 'path', patterns: [], branches: '**', source: 'src_payments'}, source: payments}))).toBe('the whole repository');
  });
});
