// GET /v1/trace for the fixture world: a breadth-first walk from the start node, up (to the cause), down (to the
// results) or both, up to `hops` links, with each edge's depth from the start. Records of a project the reader
// cannot see are left out of `nodes` while their edges stay, as the server does.
import type {TraceEdge, TracePage} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import type {Person} from '../world.ts';
import {members} from '../world.ts';
import {buildTraceGraph, type TraceGraph} from '../worlds/trace.ts';

let graph: TraceGraph = buildTraceGraph();

export function reset(_reader: Person, _scenario: Scenario): void {
  graph = buildTraceGraph();
}

function walk(start: string, direction: 'up' | 'down' | 'both', hops: number): TraceEdge[] {
  const out: TraceEdge[] = [];
  const seenEdges = new Set<string>();
  let frontier: {ref: string; ways: ('up' | 'down')[]}[] = [{ref: start, ways: direction === 'both' ? ['up', 'down'] : [direction]}];
  const reached = new Set([start]);
  for (let depth = 1; depth <= hops && frontier.length; depth++) {
    const next: typeof frontier = [];
    for (const {ref, ways} of frontier) {
      for (const way of ways) {
        for (const edge of graph.edges) {
          const other = way === 'up' ? (edge.from === ref ? edge.to : null) : edge.to === ref ? edge.from : null;
          if (!other || seenEdges.has(edge.id)) continue;
          seenEdges.add(edge.id);
          out.push({...edge, depth});
          if (!reached.has(other) && !graph.hidden.has(other)) {
            reached.add(other);
            next.push({ref: other, ways: [way]});
          }
        }
      }
    }
    frontier = next;
  }
  return out;
}

const trace: RouteModule = ({path, url, method, scenario, json, problem}) => {
  if (path !== '/v1/trace' || method !== 'GET') return false;
  if (scenario === 'error') {
    problem(500, 'unavailable');
    return true;
  }
  const start = url.searchParams.get('node') ?? '';
  if (graph.forbidden.has(start) || scenario === 'denied') {
    problem(403, 'forbidden');
    return true;
  }
  const startNode = graph.nodes.get(start);
  if (!startNode) {
    problem(404, 'not-found');
    return true;
  }
  const direction = (url.searchParams.get('direction') ?? 'both') as 'up' | 'down' | 'both';
  const hops = Math.min(5, Math.max(1, Number(url.searchParams.get('hops') ?? 1)));
  const edges = walk(start, direction, hops);
  const refs = new Set(edges.flatMap((edge) => [edge.from, edge.to]));
  refs.delete(start);
  const page: TracePage = {
    start: startNode,
    nodes: [...refs].filter((one) => !graph.hidden.has(one)).map((one) => graph.nodes.get(one)!).filter(Boolean),
    edges,
    next_cursor: null,
  };
  json(200, page);
  return true;
};

/** Reading another member's older session: admins and auditors with a reason; everyone else 404 (D51). */
const olderSession: RouteModule = ({path, method, request, reader, world, json, problem}) => {
  if (path !== '/v1/sessions/ses_ana_old' || method !== 'GET') return false;
  const role = members[reader].org_role;
  if (role !== 'admin' && role !== 'auditor') {
    problem(404, 'not-found');
    return true;
  }
  const reason = String(request.headers['x-baton-access-reason'] ?? '');
  if (reason.trim().length < 10) {
    problem(422, 'reason-required');
    return true;
  }
  const template = world.sessions.find((one) => one.id === 'ses_ana_cc')!;
  json(200, {
    ...template,
    id: 'ses_ana_old',
    branch: 'feat/refunds-prep',
    state: 'ended',
    started_at: '2026-12-18T14:02:00Z',
    last_seen_at: '2026-12-18T17:30:00Z',
    ended_at: '2026-12-18T17:31:00Z',
    end_reason: 'host_end',
    current_activity: null,
    latest_status: null,
    run: null,
    claims_held: 0,
  });
  return true;
};

const routes: RouteModule = async (context) => (await olderSession(context)) || trace(context);

export default routes;
