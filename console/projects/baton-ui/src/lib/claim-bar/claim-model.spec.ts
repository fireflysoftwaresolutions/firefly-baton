import {claim} from '../../../testing';
import {claimPattern} from './claim-model';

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
