// GET /v1/projects/{id}/sources and GET /v1/projects/{id}/claims-map for the fixture world: the claimed and
// recently touched paths of one source, under a root, to a depth, at most 200 children per directory.
import type {Claim, ClaimsMap, ClaimsMapClaim, ClaimsMapNode} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {at, ref, seconds, type Person, type World} from '../world.ts';
import {bindings, touched} from '../worlds/claims-map.ts';

/** A claim of the whole source: no path under it shows it, so the map answers it as a root claim (D188). */
const WHOLE = (pattern: string) => pattern === '**' || pattern === '';

/**
 * Ledger gets one claim over its whole repository: Lea Park's intent while she reviews the rounding rules, held
 * from her Claude Code without a live session there. No other flow reads Ledger's claims. The needs-attention
 * scenario also gives Raj his live claim in acme/fee-engine.
 */
export function reset(_reader: Person, scenario: Scenario, world: World): void {
  if (scenario === 'needs-attention') addRajsPage(world);
  const base = world.claims.find((one) => one.id === 'clm_lea_export');
  if (!base) return;
  world.claims.push({
    ...base,
    id: 'clm_lea_ledger',
    resource: {kind: 'path', patterns: ['**'], branches: '**', source: 'github.com/acme/ledger'},
    resource_key: 'path:github.com/acme/ledger:**',
    mode: 'intent',
    project: 'prj_ledger',
    holder: {...base.holder, session: null},
    reason: {text: 'reviewing the rounding rules', author: base.holder.member ?? null},
    queue_length: 0,
    carried_by: null,
    linked_branch: null,
  });
}

/**
 * Raj Mehta's claim on src/pricing/page.tsx in acme/fee-engine (AC-468): held from a live Claude Code session, with
 * nobody waiting, so EU fee launch's Needs attention leaves it out while it lists Ben's wait and Cara's stuck claim.
 */
function addRajsPage(world: World): void {
  const caps = world.claims.find((one) => one.id === 'clm_cara_caps');
  if (!caps) return;
  world.claims.push({
    ...caps,
    id: 'clm_raj_page',
    resource: {kind: 'path', patterns: ['src/pricing/page.tsx'], branches: '**', source: 'github.com/acme/fee-engine'},
    resource_key: 'path:github.com/acme/fee-engine:src/pricing/page.tsx',
    holder: {member: ref('raj'), your_other_session: false, agent: caps.holder.agent ? {...caps.holder.agent, id: 'agt_raj_code'} : null, device: null, session: {id: 'ses_raj_pricing', host_kind: 'claude-code', started_at: at(-30), state: 'active'}},
    reason: null,
    fencing_token: 16,
    granted_at: at(-12),
    lease_end: seconds(48),
    queue_length: 0,
    linked_branch: null,
  });
}

const CHILD_LIMIT = 200;

/** The path a claim sits on in the map: a literal path, a directory for `dir/**`, or the pattern itself. */
function home(pattern: string): {path: string; kind: ClaimsMapNode['kind']} {
  if (pattern.endsWith('/**') && !pattern.slice(0, -3).includes('*')) return {path: pattern.slice(0, -3), kind: 'dir'};
  if (pattern.endsWith('/') && !pattern.includes('*')) return {path: pattern.slice(0, -1), kind: 'dir'};
  if (/[*?[\]{}]/.test(pattern)) return {path: pattern, kind: 'pattern'};
  return {path: pattern, kind: 'file'};
}

function parentOf(path: string, kind: ClaimsMapNode['kind']): string {
  const parts = path.split('/');
  if (kind === 'pattern') {
    const literal: string[] = [];
    for (const part of parts) {
      if (/[*?[\]{}]/.test(part)) break;
      literal.push(part);
    }
    return literal.join('/');
  }
  return parts.slice(0, -1).join('/');
}

function buildNodes(claims: readonly Claim[], sourceUrl: string): Map<string, {kind: ClaimsMapNode['kind']; claims: Claim[]; touched: string | null}> {
  const nodes = new Map<string, {kind: ClaimsMapNode['kind']; claims: Claim[]; touched: string | null}>();
  const ensure = (path: string, kind: ClaimsMapNode['kind']) => {
    let found = nodes.get(path);
    if (!found) {
      found = {kind, claims: [], touched: null};
      nodes.set(path, found);
      const parent = parentOf(path, kind);
      if (parent) ensure(parent, 'dir');
    }
    return found;
  };
  for (const [path, when] of touched(sourceUrl)) ensure(path, 'file').touched = when;
  for (const claim of claims) {
    if (claim.resource.kind !== 'path' || claim.resource.source !== sourceUrl) continue;
    for (const pattern of (claim.resource.patterns ?? []).filter((one) => !WHOLE(one))) {
      const spot = home(pattern);
      ensure(spot.path, spot.kind).claims.push(claim);
    }
  }
  return nodes;
}

const claimsMap: RouteModule = ({path, url, method, world, scenario, json, problem}) => {
  const sources = /^\/v1\/projects\/([^/]+)\/sources$/.exec(path);
  if (sources && method === 'GET') {
    json(200, bindings(sources[1]));
    return true;
  }
  const map = /^\/v1\/projects\/([^/]+)\/claims-map$/.exec(path);
  if (!map || method !== 'GET') return false;
  if (scenario === 'error') {
    problem(500, 'unavailable');
    return true;
  }
  if (scenario === 'denied') {
    problem(403, 'forbidden');
    return true;
  }
  const project = map[1];
  const bound = bindings(project);
  const binding = bound.find((one) => one.source.id === url.searchParams.get('source')) ?? bound[0];
  if (!binding) {
    problem(404, 'not-found');
    return true;
  }
  const live = world.claims.filter((claim) => claim.project === project && (claim.state === 'granted' || claim.state === 'waiting'));
  const nodes = scenario === 'empty' ? new Map() : buildNodes(live, binding.source.normalized_url);
  const under = url.searchParams.get('under') ?? '';
  const depth = Math.min(10, Math.max(1, Number(url.searchParams.get('depth') ?? 3)));
  const level = (one: string) => one.split('/').length;
  const childrenOf = new Map<string, string[]>();
  for (const [one, entry] of nodes) {
    const parent = parentOf(one, entry.kind);
    childrenOf.set(parent, [...(childrenOf.get(parent) ?? []), one]);
  }
  for (const list of childrenOf.values()) list.sort();
  const out: ClaimsMapNode[] = [];
  const visit = (parent: string) => {
    for (const one of (childrenOf.get(parent) ?? []).slice(0, CHILD_LIMIT)) {
      const entry = nodes.get(one)!;
      if (level(one) - (under ? level(under) : 0) > depth) continue;
      out.push({
        path: one,
        kind: entry.kind,
        claims: entry.claims.map((claim: Claim) => ({
          claim: claim.id,
          mode: claim.mode,
          holder: claim.holder,
          lease_end: claim.lease_end ?? {at: claim.wait_until ?? new Date().toISOString(), seconds_remaining: 0},
          queue_length: claim.queue_length,
        })),
        recently_touched_at: entry.touched,
        children: (childrenOf.get(one) ?? []).length,
      });
      visit(one);
    }
  };
  visit(under);
  // The claims over the root that no node under it shows: the whole source's, when the map starts at its top.
  const rootClaims: ClaimsMapClaim[] =
    scenario === 'empty' || under
      ? []
      : live
          .filter((claim) => claim.resource.kind === 'path' && claim.resource.source === binding.source.normalized_url && (claim.resource.patterns ?? []).some(WHOLE))
          .map((claim) => ({claim: claim.id, mode: claim.mode, holder: claim.holder, lease_end: claim.lease_end ?? {at: new Date().toISOString(), seconds_remaining: 0}, queue_length: claim.queue_length}));
  const answer: ClaimsMap = {project, source: binding.source.id, root: under, root_claims: rootClaims, nodes: out, built_from: 'claims and journaled paths of the last 30 days'};
  json(200, answer);
  return true;
};

export default claimsMap;
