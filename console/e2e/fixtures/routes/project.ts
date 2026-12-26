// A project's pages for the fixture world: the project with its latest status and generated part, its handoff note
// and sources, its milestones (EU fee launch counts them from the work board's cards), who may work in it (the team
// and grants), the overview report, its settings, and archiving, refused while work is live (D145).
import type {Milestone, Note, NoteGenerated, Project, ProjectOverview} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, RouteContext, Scenario} from '../server.ts';
import {members, ref, teams, type Person} from '../world.ts';
import {itemsState} from '../worlds/items.ts';
import {buildProjectWorld, projectState} from '../worlds/project.ts';
import {workState} from '../worlds/work.ts';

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

const OPEN = ['backlog', 'ready', 'in_progress', 'blocked', 'in_review'] as const;

/** A milestone with its counts from the board's cards, as the server counts them. */
function counted(milestone: Milestone): Milestone {
  if (milestone.project.id !== 'prj_eu_fee_launch' || milestone.state !== 'open') return milestone;
  const cards = workState.cards.filter((card) => card.milestone?.id === milestone.id && card.state !== 'canceled');
  const byState = Object.fromEntries(OPEN.map((state) => [state, cards.filter((card) => card.state === state).length])) as Milestone['open_by_state'];
  return {...milestone, items_total: cards.length, items_done: cards.filter((card) => card.state === 'done').length, open_by_state: byState, overdue_items: cards.filter((card) => card.overdue).length};
}

const reason = (input: Record<string, unknown>) => (typeof input['reason'] === 'string' ? input['reason'].trim() : '');

const project: RouteModule = async (context) => {
  const {path, method, world, json, problem, scenario, url, reader, body, emit} = context;
  if (path === '/v1/handoffs' && method === 'GET') {
    const projectId = url.searchParams.get('project');
    const pending = url.searchParams.get('pending') === 'true';
    const items = world.handoffs.filter((handoff) => (!projectId || handoff.project === projectId) && (!pending || handoff.state === 'proposed' || handoff.state === 'acknowledged'));
    return (json(200, {items, next_cursor: null}), true);
  }

  if (path === '/v1/reports/project-overview' && method === 'GET') {
    const found = world.projects.find((one) => one.id === url.searchParams.get('project'));
    if (!found) return (problem(404, 'not-found'), true);
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    const cards = found.id === 'prj_eu_fee_launch' ? workState.cards : [];
    const open = cards.filter((card) => (OPEN as readonly string[]).includes(card.state));
    const people = new Map<string, {person: {id: string; display_name: string}; items: number; agents: Map<string, {agent: {id: string; host_kind: string; label?: string}; items: number}>}>();
    for (const card of open) {
      const who = card.responsible;
      if (!who?.member || who.kind === 'team') continue;
      const row = people.get(who.member.id) ?? {person: who.member, items: 0, agents: new Map()};
      row.items += 1;
      if (who.agent) row.agents.set(who.agent.id, {agent: who.agent, items: (row.agents.get(who.agent.id)?.items ?? 0) + 1});
      people.set(who.member.id, row);
    }
    const report: ProjectOverview = {
      project: {id: found.id, key: found.key, name: found.name, status: found.status, priority: found.priority, health: 'at_risk', health_reason: 'In progress is over its limit', time_zone: found.time_zone ?? 'Europe/Madrid'},
      milestones: (projectState.world.milestones.get(found.id) ?? []).map(counted).filter((one) => one.state === 'open'),
      open_by_state: Object.fromEntries(OPEN.map((state) => [state, open.filter((card) => card.state === state).length])),
      open_by_person: [...people.values()].sort((a, b) => a.person.display_name.localeCompare(b.person.display_name)).map((row) => ({person: row.person, items: row.items, agents: [...row.agents.values()]})),
      unassigned_items: open.filter((card) => !card.responsible).length,
      unassigned_steps: found.id === 'prj_eu_fee_launch' ? 3 : 0,
      overdue_items: open.filter((card) => card.overdue).length,
      blocked_items: open.filter((card) => card.state === 'blocked').length,
      over_limit_columns: [],
      take_requests_waiting: [],
      step_approvals_waiting: [],
      runs_active: [],
      needs_new_responsible: [],
      live_sessions: world.sessions.filter((session) => session.project?.id === found.id && session.state !== 'ended').length,
      latest_status: projectState.world.latestStatus.get(found.id) ?? null,
    } as ProjectOverview;
    return (json(200, report), true);
  }

  const milestoneMatch = /^\/v1\/milestones\/([^/:]+)(\/transitions)?$/.exec(path);
  if (milestoneMatch) {
    const all = [...projectState.world.milestones.values()].flat();
    const found = all.find((one) => one.id === milestoneMatch[1]);
    if (!found) return (problem(404, 'not-found'), true);
    const input = await body();
    if (milestoneMatch[2] && method === 'POST') {
      const event = String(input['event']);
      const open = counted(found).items_total - counted(found).items_done;
      if ((event !== 'close' || open > 0) && reason(input).length < 10) return (problem(422, 'reason-required'), true);
      found.state = event === 'close' ? 'done' : event === 'cancel' ? 'canceled' : 'open';
      found.closed_at = found.state === 'open' ? null : new Date().toISOString();
      found.version += 1;
      emit('milestone.changed', `milestone:${found.id}`, found.project.id);
      return (json(200, counted(found)), true);
    }
    if (method === 'PATCH') {
      if (typeof input['name'] === 'string') found.name = input['name'];
      if ('due_date' in input) found.due_date = (input['due_date'] as string | null) ?? null;
      found.version += 1;
      return (json(200, counted(found)), true);
    }
    if (method === 'GET') return (json(200, counted(found)), true);
    return false;
  }

  const unbind = /^\/v1\/projects\/([^/:]+)\/sources\/([^/]+)$/.exec(path);
  if (unbind && method === 'DELETE') {
    const bindings = projectState.world.bindings.get(unbind[1]) ?? [];
    if (!bindings.some((one) => one.id === unbind[2])) return (problem(404, 'not-found'), true);
    projectState.world.bindings.set(unbind[1], bindings.filter((one) => one.id !== unbind[2]));
    return (json(200, {}), true);
  }

  // New project (createProject, D186): a team's leads for their team and the admins for any; never a repository.
  if (path === '/v1/projects' && method === 'POST') {
    const input = await body();
    const team = teams.find((one) => one.id === (input['team'] ?? teams[0].id));
    if (!team) return (problem(404, 'not-found'), true);
    const lead = (team.members ?? []).some((one) => one.member.id === members[reader].id && one.role === 'lead');
    if (!lead && members[reader].org_role !== 'admin') return (problem(403, 'forbidden'), true);
    const key = String(input['key'] ?? '');
    const name = String(input['name'] ?? '').trim();
    const errors = [
      ...(/^[a-z0-9._-]+(\/[a-z0-9._-]+){1,6}$/.test(key) ? [] : [{pointer: '/key', message: 'Use lowercase letters, digits, dots, dashes and underscores.'}]),
      ...(name && name.length <= 200 ? [] : [{pointer: '/name', message: 'Name it in 1 to 200 characters.'}]),
      ...['remote_url', 'default_branch'].filter((field) => field in input).map((field) => ({pointer: `/${field}`, message: 'A repository is a source: add it on the Sources page.'})),
    ];
    if (errors.length) return (problem(422, 'validation', {errors}), true);
    if (world.projects.some((one) => one.key === key)) return (problem(409, 'conflict', {detail: `${key} is taken.`}), true);
    const created = {
      id: `prj_${key.split('/').slice(1).join('_').replace(/[^a-z0-9]+/g, '_')}`,
      key,
      name,
      team: {id: team.id, name: team.name},
      visibility: input['visibility'] === 'team' ? 'team' : 'organization',
      status: 'active',
      priority: 'normal',
      tags: [],
      your_role: 'maintainer',
      time_zone: String(input['time_zone'] ?? 'Europe/Madrid'),
      default_item_type: String(input['default_item_type'] ?? 'task'),
      open_to_take_default: input['open_to_take_default'] === true,
      version: 1,
    } as Project;
    world.projects.push(created);
    emit('project.created', `project:${created.id}`, created.id);
    return (json(201, created), true);
  }
  const match = /^\/v1\/projects\/([^/:]+)(\/note|\/sources|\/milestones|\/grants(?:\/([^/]+))?|:archive|:unarchive)?$/.exec(path);
  if (!match) return false;
  const found = world.projects.find((one) => one.id === match[1] || one.key === match[1]) as (Project & {archived?: Project['archived']}) | undefined;
  if (scenario === 'error' && method === 'GET') return (problem(500, 'unavailable'), true);
  if ((scenario === 'denied' && method === 'GET') || !found) return (problem(found ? 403 : 404, found ? 'forbidden' : 'not-found'), true);
  const maintainer = found.your_role === 'maintainer';
  const part = match[2] ?? '';

  if (!part && method === 'GET') {
    return (json(200, {...found, time_zone: found.time_zone ?? 'Europe/Madrid', team_leads: found.team_leads ?? [ref('lea')], latest_status: projectState.world.latestStatus.get(found.id) ?? null, generated: generated(context, found.id)}, {ETag: `"${found.version}"`}), true);
  }
  if (!part && method === 'PATCH') {
    if (!maintainer) return (problem(403, 'forbidden'), true);
    if (found.archived) return (problem(422, 'archived-project'), true);
    const input = await body();
    for (const key of ['name', 'status', 'priority', 'tags', 'time_zone', 'default_item_type', 'open_to_take_default', 'visibility'] as const) if (key in input) (found as Record<string, unknown>)[key] = input[key];
    found.version += 1;
    emit('project.updated', `project:${found.id}`, found.id);
    return (json(200, found, {ETag: `"${found.version}"`}), true);
  }
  if (part === ':archive' && method === 'POST') {
    if (!maintainer) return (problem(403, 'forbidden'), true);
    const input = await body();
    if (reason(input).length < 10) return (problem(422, 'reason-required'), true);
    const live = world.claims.filter((claim) => claim.project === found.id && claim.state === 'granted');
    const locks = found.id === 'prj_eu_fee_launch' ? workState.cards.filter((card) => card.id === 'RS-ii8vx2k4m9pq').map((card) => card.id) : [];
    if (live.length || locks.length) {
      return (problem(409, 'work-in-flight', {detail: `${live.length + locks.length + (locks.length ? 1 : 0)} things are live here`, blocking: {claims: live.map((claim) => claim.id), locks, runs: locks.length ? ['run_01jfb0q4z6x8n2m4k6h8g0f2b1'] : []}} as never), true);
    }
    found.archived = {at: new Date().toISOString(), by: {member: ref(reader), agent: null, device: null, session: null, trust: 'console', at: new Date().toISOString()}, reason: {text: reason(input), author: ref(reader)}, from_status: (found.status === 'archived' ? 'active' : found.status) as 'active'};
    found.status = 'archived';
    return (json(200, found), true);
  }
  if (part === ':unarchive' && method === 'POST') {
    if (!maintainer) return (problem(403, 'forbidden'), true);
    const input = await body();
    if (reason(input).length < 10) return (problem(422, 'reason-required'), true);
    found.status = found.archived?.from_status ?? 'active';
    found.archived = null;
    return (json(200, found), true);
  }
  if (part === '/note' && method === 'GET') {
    const note: Note = {project: found.id, sections: projectState.world.notes.get(found.id) ?? [], generated: generated(context, found.id)};
    return (json(200, note), true);
  }
  if (part === '/sources' && method === 'GET') return (json(200, projectState.world.bindings.get(found.id) ?? []), true);
  if (part === '/milestones' && method === 'GET') {
    const list = (projectState.world.milestones.get(found.id) ?? []).map(counted);
    return (json(200, {items: list, next_cursor: null}), true);
  }
  if (part === '/milestones' && method === 'POST') {
    if (!maintainer) return (problem(403, 'forbidden'), true);
    const input = await body();
    const name = String(input['name'] ?? '').trim();
    const list = projectState.world.milestones.get(found.id) ?? [];
    if (!name) return (problem(422, 'validation', {errors: [{pointer: '/name', message: 'Name the milestone.'}]}), true);
    if (list.some((one) => one.name === name)) return (problem(409, 'conflict', {detail: `${found.name} already has a milestone named ${name}.`}), true);
    const created: Milestone = {id: `mst_${name.toLowerCase().replace(/\W+/g, '_')}`, project: {id: found.id, key: found.key}, name, due_date: (input['due_date'] as string) || null, description: input['description'] ? {text: String(input['description']), author: ref(reader)} : null, state: 'open', items_done: 0, items_total: 0, open_by_state: {backlog: 0, ready: 0, in_progress: 0, blocked: 0, in_review: 0}, overdue_items: 0, created_at: new Date().toISOString(), version: 1};
    projectState.world.milestones.set(found.id, [...list, created]);
    return (json(201, created), true);
  }
  if (part.startsWith('/grants')) {
    const grants = projectState.world.grants.get(found.id) ?? [];
    if (method === 'GET') return (json(200, grants.map(({reason: _reason, ...grant}) => grant)), true);
    if (!maintainer) return (problem(403, 'forbidden'), true);
    const [memberId, action] = (match[3] ?? '').split(':');
    const person = (Object.keys(members) as Person[]).find((one) => members[one].id === memberId);
    if (!person) return (problem(404, 'not-found'), true);
    // What a revoke moves (previewProjectGrantRevoke): the member's open items and claims in the project.
    if (action === 'revoke-preview' && method === 'GET') {
      const items = workState.cards.filter((card) => card.responsible?.member?.id === memberId && card.state !== 'done' && card.state !== 'canceled').map((card) => card.id);
      const claims = world.claims.filter((claim) => claim.project === found.id && claim.state === 'granted' && claim.holder.member?.id === memberId).map((claim) => claim.id);
      return (json(200, {people: items.length || claims.length ? [{member: ref(person), items, locks: [], claims, parked_claims: [], running_steps: []}] : []}), true);
    }
    if (action === 'revoke' && method === 'POST') {
      const input = await body();
      if (reason(input).length < 10) return (problem(422, 'reason-required'), true);
      const to = Object.values(members).find((one) => one.id === input['work_to']);
      if (to) for (const card of workState.cards.filter((one) => one.responsible?.member?.id === memberId)) card.responsible = {kind: 'person', member: {id: to.id, display_name: to.display_name}, team: null, agent: null};
      projectState.world.grants.set(found.id, grants.filter((one) => one.member.id !== memberId));
      context.response.writeHead(204);
      context.response.end();
      return true;
    }
    if (method === 'PUT') {
      const input = await body();
      if (reason(input).length < 10) return (problem(422, 'reason-required'), true);
      const grant = {member: ref(person), role: input['role'] as 'contributor', granted_by: ref(reader), granted_at: new Date().toISOString(), reason: {text: reason(input), author: ref(reader)}};
      projectState.world.grants.set(found.id, [...grants.filter((one) => one.member.id !== memberId), grant]);
      return (json(200, grant), true);
    }
    if (method === 'DELETE') {
      projectState.world.grants.set(found.id, grants.filter((one) => one.member.id !== memberId));
      return (json(200, {}), true);
    }
  }
  return false;
};

export default project;
