// What the claims map shows besides the claims of world.ts: the project's sources and the paths agents touched in
// the last 30 days, at the one moment. Test data only. Typed by the contract.
import type {SourceBinding} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at} from '../world.ts';

/** The repositories bound to each project. Payments has its code and its documents. */
export function bindings(projectId: string): SourceBinding[] {
  const bind = (id: string, url: string): SourceBinding => ({
    id: `bnd_${id}`,
    project: projectId,
    source: {id: `src_${id}`, kind: 'git', normalized_url: url, display_url: url},
    path_prefix: '',
    created_at: '2026-11-02T09:00:00Z',
  });
  if (projectId === 'prj_eu_fee_launch') {
    // EU fee launch: a document library, a research corpus, a dataset, a watched folder and a repository (D136).
    const source = (id: string, kind: SourceBinding['source']['kind'], provider: SourceBinding['source']['provider'], url: string, name: string, extra: Partial<SourceBinding['source']> = {}): SourceBinding => ({
      id: `bnd_${id}`,
      project: projectId,
      source: {id: `src_${id}`, kind, provider, normalized_url: url, display_url: name, ...extra},
      path_prefix: '',
      created_at: '2026-12-01T09:00:00Z',
    });
    return [
      source('pricing', 'documents', 'sharepoint', 'acme.sharepoint.com/sites/pricing', 'Pricing'),
      source('benchmarks', 'corpus', 'other', 'baton://corpus/eu-fee-benchmarks', 'EU fee benchmarks', {corpus_version: 3}),
      source('orders', 'dataset', 'bigquery', 'bigquery://acme-analytics/sales', 'acme-analytics'),
      source('share', 'folder', 'local', 'pricing-share', 'Pricing share'),
      source('fee_engine', 'git', 'git', 'github.com/acme/fee-engine', 'github.com/acme/fee-engine'),
    ];
  }
  if (projectId === 'prj_fee_study') {
    const other = (id: string, kind: SourceBinding['source']['kind'], provider: SourceBinding['source']['provider'], url: string, name: string): SourceBinding => ({
      id: `bnd_${id}`,
      project: projectId,
      source: {id: `src_${id}`, kind, provider, normalized_url: url, display_url: name},
      path_prefix: '',
      created_at: '2026-12-01T09:00:00Z',
    });
    return [other('pricing', 'documents', 'sharepoint', 'acme.sharepoint.com/sites/pricing', 'Pricing'), other('share', 'folder', 'local', 'pricing-share', 'Pricing share'), other('orders', 'dataset', 'postgresql', 'warehouse/sales.orders', 'sales.orders')];
  }
  if (projectId === 'prj_payments') return [bind('payments', 'github.com/acme/payments'), bind('payments_docs', 'github.com/acme/payments-docs')];
  if (projectId === 'prj_ledger') return [bind('ledger', 'github.com/acme/ledger')];
  if (projectId === 'prj_website') return [bind('website', 'github.com/acme/website')];
  return [];
}

/** Paths touched in the last 30 days, with when, by source. */
export function touched(sourceUrl: string): Map<string, string> {
  // The watched folder: a save of the DE interview notes on ana-mbp.
  if (sourceUrl === 'pricing-share') return new Map([['drafts/de-interviews.md', at(-18)]]);
  if (sourceUrl === 'github.com/acme/fee-engine') return new Map([['src/fees/caps/eu.py', at(-9)]]);
  if (sourceUrl !== 'github.com/acme/payments') return new Map();
  const paths = new Map<string, string>([
    ['src/api/users.py', at(-11)],
    ['src/api/refunds.py', at(-30)],
    ['src/api/routes.py', at(-52)],
    ['src/billing/fees.py', at(-95)],
    ['src/ledger/rounding.py', at(-60)],
    ['migrations/0042_fee_table.py', '2026-12-20T15:10:00Z'],
    ['CHANGELOG.md', '2026-12-20T17:00:00Z'],
  ]);
  // A generated directory with more files than the map sends at once.
  for (let index = 1; index <= 2040; index++) paths.set(`src/generated/model_${String(index).padStart(4, '0')}.py`, '2026-12-19T12:00:00Z');
  return paths;
}
