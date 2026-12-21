// The project overview's reads for the fixture world: the project with its latest status and generated part, its
// handoff note, its sources, and the handoffs waiting in it.
import type {Note, NoteGenerated} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, RouteContext, Scenario} from '../server.ts';
import type {Person} from '../world.ts';
import {itemsState} from '../worlds/items.ts';
import {buildProjectWorld, projectState} from '../worlds/project.ts';

export function reset(_reader: Person, _scenario: Scenario): void {
  projectState.world = buildProjectWorld();
}

function generated({world}: RouteContext, projectId: string): NoteGenerated {
  const items = itemsState.world.items.filter((item) => item.project?.id === projectId);
  const open = items.filter((item) => item.state !== 'done' && item.state !== 'canceled');
  return {
    branches: [...new Set(world.sessions.filter((session) => session.project?.id === projectId && session.branch).map((session) => session.branch as string))].sort(),
    open_items: open.length,
    now_items: open.filter((item) => item.bucket === 'now').length,
    live_sessions: world.sessions.filter((session) => session.project?.id === projectId && session.state !== 'ended').length,
    // Claimed resources, one per resource with all its holders (F8): a shared claim with two holders counts once.
    active_claims: new Set(world.claims.filter((claim) => claim.project === projectId && claim.state === 'granted').map((claim) => claim.resource_key)).size,
    latest_commits: projectId === 'prj_payments' ? ['c3d4e5f'] : [],
  };
}

const project: RouteModule = (context) => {
  const {path, method, world, json, problem, scenario, url} = context;
  if (method !== 'GET') return false;
  if (path === '/v1/handoffs') {
    const projectId = url.searchParams.get('project');
    const pending = url.searchParams.get('pending') === 'true';
    const items = world.handoffs.filter(
      (handoff) => (!projectId || handoff.project === projectId) && (!pending || handoff.state === 'proposed' || handoff.state === 'acknowledged'),
    );
    json(200, {items, next_cursor: null});
    return true;
  }
  const match = /^\/v1\/projects\/([^/:]+)(\/note|\/sources)?$/.exec(path);
  if (!match) return false;
  const found = world.projects.find((one) => one.id === match[1] || one.key === match[1]);
  if (scenario === 'error') {
    problem(500, 'unavailable');
    return true;
  }
  if (scenario === 'denied' || !found) {
    problem(found ? 403 : 404, found ? 'forbidden' : 'not-found');
    return true;
  }
  if (!match[2]) {
    json(200, {...found, latest_status: projectState.world.latestStatus.get(found.id) ?? null, generated: generated(context, found.id)}, {ETag: `"${found.version}"`});
    return true;
  }
  if (match[2] === '/note') {
    const note: Note = {project: found.id, sections: projectState.world.notes.get(found.id) ?? [], generated: generated(context, found.id)};
    json(200, note);
    return true;
  }
  json(200, projectState.world.bindings.get(found.id) ?? []);
  return true;
};

export default project;
