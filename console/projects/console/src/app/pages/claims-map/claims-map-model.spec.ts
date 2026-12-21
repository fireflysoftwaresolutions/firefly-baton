import type {Claim, ClaimsMapNode} from 'baton-ui';
import {ben, claim, holder, lea} from 'baton-ui/testing';
import {buildTree, describeRow, entriesOf, mapAnswer, missingClaims, nodeName, openForClaims, parentOf, patternCovers, policyNote, sortClaims} from './claims-map-model';

const path = (patterns: string[]) => ({kind: 'path' as const, patterns, branches: '**', source: 'github.com/acme/payments'});
const anaApi = claim({id: 'clm_api', resource: path(['src/api/**']), resource_key: 'k:api', queue_length: 1});
const benWaits = claim({id: 'clm_wait', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, holder: holder(ben), resource: path(['src/api/users.py']), resource_key: 'k:users'});
const benShared = claim({id: 'clm_arch_ben', mode: 'shared', holder: holder(ben), resource: path(['docs/architecture.md']), resource_key: 'k:arch', queue_length: 0});
const leaShared = claim({id: 'clm_arch_lea', mode: 'shared', holder: holder(lea), resource: path(['docs/architecture.md']), resource_key: 'k:arch', queue_length: 0});
const benSql = claim({id: 'clm_sql', holder: holder(ben), resource: path(['src/**/*.sql']), resource_key: 'k:sql', queue_length: 0});
const all = [anaApi, benWaits, benShared, leaShared, benSql];
const byId = new Map<string, Claim>(all.map((one) => [one.id, one]));
const summary = (one: Claim) => ({claim: one.id, mode: one.mode, holder: one.holder, lease_end: one.lease_end ?? {at: '2026-12-21T10:00:00Z', seconds_remaining: 0}, queue_length: one.queue_length});
const mapNode = (nodePath: string, kind: ClaimsMapNode['kind'], children: number, claims: Claim[] = [], touched: string | null = null): ClaimsMapNode => ({path: nodePath, kind, children, claims: claims.map(summary), recently_touched_at: touched});

const nodes: ClaimsMapNode[] = [
  mapNode('src', 'dir', 3),
  mapNode('src/api', 'dir', 2, [anaApi]),
  mapNode('src/api/users.py', 'file', 0, [benWaits], '2026-12-21T09:31:00Z'),
  mapNode('src/api/refunds.py', 'file', 0, [], '2026-12-21T09:12:00Z'),
  mapNode('src/**/*.sql', 'pattern', 0, [benSql]),
  mapNode('src/generated', 'dir', 2040),
  mapNode('src/generated/model_0001.py', 'file', 0),
  mapNode('docs', 'dir', 1),
  mapNode('docs/architecture.md', 'file', 0, [benShared, leaShared]),
  mapNode('migrations', 'dir', 4),
];
const described = () => 'described';

describe('claims map model', () => {
  it('puts a pattern under its deepest literal directory and names nodes as rows show them', () => {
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

  it('orders directories, then files, then patterns; leaves unloaded branches to load and offers the rest of a long one', () => {
    const tree = buildTree(entriesOf(nodes, byId), '', 'all', '', described);
    expect(tree.roots.map((root) => root.name)).toEqual(['docs/', 'migrations/', 'src/']);
    const src = tree.roots[2];
    expect(src.children?.map((child) => child.name)).toEqual(['api/', 'generated/', '**/*.sql']);
    const migrations = tree.roots[1];
    expect(migrations.hasChildren).toBe(true);
    expect(migrations.children).toBeUndefined();
    expect(src.children?.[1].more).toBe(2039);
  });

  it('opens no directory by itself while nothing is filtered, so the claimed branches decide what opens', () => {
    const tree = buildTree(entriesOf(nodes, byId), '', 'all', '', described);
    expect([...tree.openForMatches]).toEqual([]);
    expect([...buildTree(entriesOf(nodes, byId), '', 'all', 'users', described).openForMatches].sort()).toEqual(['src', 'src/api']);
  });

  it('labels a baton with its holder when the claim is the path itself, and counts shared holders', () => {
    const tree = buildTree(entriesOf(nodes, byId), '', 'all', '', described);
    expect(tree.rows.get('src/api')?.labels.get('clm_api')).toBeUndefined();
    expect(tree.rows.get('src/api/users.py')?.labels.get('clm_wait')).toBe('Ben');
    expect(tree.rows.get('docs/architecture.md')?.labels.get('clm_arch_ben')).toBe('2 holders');
    expect(tree.rows.get('src')?.below).toBe(3);
  });

  it('keeps only matching paths and their directories when finding or showing a kind, and opens them', () => {
    const found = buildTree(entriesOf(nodes, byId), '', 'all', 'users', described);
    expect(found.roots.map((root) => root.id)).toEqual(['src']);
    expect(found.roots[0].children?.map((child) => child.id)).toEqual(['src/api']);
    expect([...found.openForMatches].sort()).toEqual(['src', 'src/api']);
    expect(found.matchOrder).toEqual(['src/api/users.py']);
    const waiting = buildTree(entriesOf(nodes, byId), '', 'waiting', '', described);
    expect([...waiting.matchOrder].sort()).toEqual(['src/api', 'src/api/users.py']);
  });

  it('describes a node for screen readers with its claims, what is below and the last touch', () => {
    const tree = buildTree(entriesOf(nodes, byId), '', 'all', '', described);
    const zone = 'Europe/Madrid';
    const now = new Date('2026-12-21T10:42:00+01:00');
    expect(describeRow(tree.rows.get('src/api')!, now, zone, true)).toBe('src/api, directory, 1 claim: exclusive, Ana Ruiz, until 10:52, 1 waiting, on src/api/**');
    expect(describeRow(tree.rows.get('src')!, now, zone, false)).toBe('src, directory, 3 claims below');
    expect(describeRow(tree.rows.get('src/api/refunds.py')!, now, zone, true)).toBe('src/api/refunds.py, file, touched 10:12');
    expect(describeRow(tree.rows.get('docs/architecture.md')!, now, zone, true)).toBe('docs/architecture.md, file, 1 claim: shared, 2 holders: Ben Okafor and Lea Park, until 10:52');
    expect(tree.rows.get('docs/architecture.md')?.bars.map((one) => one.id)).toEqual(['clm_arch_ben']);
  });

  it('answers with the claims the map lists, a shared resource once, and who waits for what', () => {
    expect(mapAnswer(all, 'Payments')).toBe('3 claims in Payments. 1 has someone waiting: Ben Okafor waits for src/api/users.py.');
    expect(mapAnswer([benShared, leaShared], 'Payments')).toBe('1 claim in Payments. No one waits for any of them.');
    expect(mapAnswer([], 'Payments')).toBe('No claims in Payments right now.');
  });

  it('says which claims are parked for whose next session', () => {
    const parked = (id: string, key: string) => claim({id, lease_class: 'parked', holder: holder(lea, {session: null}), resource_key: key, queue_length: 0});
    expect(mapAnswer([parked('p1', 'k1'), parked('p2', 'k2'), anaApi, benWaits], 'Payments')).toBe(
      '3 claims in Payments. 2 are parked for Lea Park until Lea’s next session in Payments; 1 has someone waiting.',
    );
  });

  it('sorts the claims table by a column, keeping ties in path order', () => {
    expect(sortClaims(all, 'holder', 'ascending').map((one) => one.id)).toEqual(['clm_api', 'clm_arch_ben', 'clm_sql', 'clm_wait', 'clm_arch_lea']);
    expect(sortClaims(all, 'path', 'descending').map((one) => one.id)[0]).toBe('clm_wait');
  });

  it('notes exempt and shared-by-default paths from the policy', () => {
    const exempt = ['uv.lock', 'package-lock.json', '**/dist/**'];
    expect(policyNote('uv.lock', exempt, ['CHANGELOG.md'])).toBe('exempt: never claimed automatically');
    expect(policyNote('web/dist/app.js', exempt, [])).toBe('exempt: never claimed automatically');
    expect(policyNote('CHANGELOG.md', exempt, ['CHANGELOG.md'])).toBe('shared by default');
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
