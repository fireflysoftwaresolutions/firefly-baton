import type {Lesson} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {ARRIVING, IMPORTED_COUNT, agentLessons, importedId, importedLesson, launchLessons} from '../worlds/lessons.ts';
import {members, teams, type Person, type World} from '../world.ts';

interface Confirmation {
  by: string;
  at: string;
}

let agents: Lesson[] = agentLessons();
let launch: Lesson[] = launchLessons();
let importedTotal = IMPORTED_COUNT;
let arrived = false;
let none = false;
const confirmed = new Map<string, Confirmation>();

/** Lessons start unconfirmed; the import brings 2,400, and 12 more arrive during the first bulk confirmation. */
export function reset(_reader: Person, scenario: Scenario, _world: World): void {
  agents = agentLessons();
  launch = launchLessons();
  importedTotal = IMPORTED_COUNT;
  arrived = false;
  none = scenario === 'empty' || scenario === 'new-org';
  confirmed.clear();
}

/** Someone else confirms Cara Lind's lesson just before the reader does, as a race in the console would. */
const RACED = 'L-cara0round01';
const RACE: Confirmation = {by: members.ben.id, at: '2026-12-21T09:40:00Z'};

function withConfirmation(lesson: Lesson): Lesson {
  const done = confirmed.get(lesson.id);
  return done ? {...lesson, shared: true, confirmed_by: done.by, confirmed_at: done.at, version: lesson.version + 1} : lesson;
}

function find(id: string): Lesson | null {
  const agent = agents.find((one) => one.id === id) ?? launch.find((one) => one.id === id);
  if (agent) return withConfirmation(agent);
  const match = /^L-imp([0-9a-z]{8})$/.exec(id);
  const index = match ? parseInt(match[1], 36) : -1;
  return index >= 0 && index < importedTotal && importedId(index) === id ? withConfirmation(importedLesson(index)) : null;
}

/**
 * The lessons of a project in server order, with what selects them: EU fee launch's agents' lessons; Payments' agents'
 * newest first and then the import. Without a project, both.
 */
function select(filter: {project: string | null; shared: string | null; trust: string | null; by: string | null; ids?: readonly string[]}): Lesson[] {
  if (none) return [];
  const all: Lesson[] = [];
  if ((!filter.project || filter.project === 'prj_eu_fee_launch') && filter.trust !== 'imported') all.push(...launch.map(withConfirmation));
  if (filter.project && filter.project !== 'prj_payments') return all.filter((lesson) => matches(lesson, filter));
  if (filter.trust !== 'imported') all.push(...agents.map(withConfirmation));
  if (!filter.trust || filter.trust === 'imported') for (let index = 0; index < importedTotal; index++) all.push(withConfirmation(importedLesson(index)));
  return all.filter((lesson) => matches(lesson, filter));
}

function matches(lesson: Lesson, filter: {shared: string | null; trust: string | null; by: string | null; ids?: readonly string[]}): boolean {
  return Boolean(
    (filter.shared !== 'false' || !lesson.shared) &&
    (filter.shared !== 'true' || lesson.shared) &&
    (!filter.trust || lesson.recorded_trust === filter.trust) &&
    (!filter.by || lesson.recorded_by === filter.by) &&
    (!filter.ids || filter.ids.includes(lesson.id)),
  );
}

/** listLessons, getLesson, confirmLesson and confirmLessons, and the one team the confirmation dialog counts. */
const lessons: RouteModule = async ({path, method, url, json, problem, body, reader, scenario, emit}) => {
  const team = /^\/v1\/teams\/([^/:]+)$/.exec(path);
  if (team && method === 'GET') {
    const found = teams.find((one) => one.id === team[1]);
    return (found ? json(200, found) : problem(404, 'not-found'), true);
  }
  if (!path.startsWith('/v1/lessons')) return false;
  if (scenario === 'error') return (problem(503, 'unavailable'), true);
  const canConfirm = members[reader].org_role !== 'auditor';

  if (path === '/v1/lessons' && method === 'GET') {
    const found = select({
      project: url.searchParams.get('project'),
      shared: url.searchParams.get('shared'),
      trust: url.searchParams.get('recorded_trust'),
      by: url.searchParams.get('recorded_by'),
    });
    const offset = Number(url.searchParams.get('cursor') ?? 0) || 0;
    const limit = Math.min(200, Number(url.searchParams.get('limit') ?? 50) || 50);
    const next = offset + limit < found.length ? String(offset + limit) : null;
    return (json(200, {items: found.slice(offset, offset + limit), next_cursor: next, total: found.length}), true);
  }

  if (path === '/v1/lessons:confirm' && method === 'POST') {
    if (!canConfirm) return (problem(403, 'forbidden'), true);
    const input = await body();
    const filter = {
      project: String(input['project'] ?? ''),
      shared: 'false',
      trust: (input['recorded_trust'] as string | undefined) ?? null,
      by: (input['recorded_by'] as string | undefined) ?? null,
      ids: input['lessons'] as string[] | undefined,
    };
    if (!arrived && filter.trust === 'imported') {
      arrived = true;
      importedTotal += ARRIVING;
    }
    const selected = select(filter);
    if (selected.length !== Number(input['expected_count'])) return (problem(409, 'selection-changed', {current_count: selected.length}), true);
    const at = new Date().toISOString();
    for (const lesson of selected) confirmed.set(lesson.id, {by: members[reader].id, at});
    return (json(200, {confirmed: selected.length}), true);
  }

  const one = /^\/v1\/lessons\/([^/:]+)(:confirm)?$/.exec(path);
  if (!one) return false;
  const lesson = find(one[1]);
  if (!lesson) return (problem(404, 'not-found'), true);
  if (!one[2] && method === 'GET') return (json(200, lesson), true);
  if (one[2] && method === 'POST') {
    if (!canConfirm) return (problem(403, 'forbidden'), true);
    const input = await body();
    if (lesson.id === RACED && !confirmed.has(RACED)) confirmed.set(RACED, RACE);
    const current = find(lesson.id)!;
    if (current.shared || Number(input['base_version']) !== current.version) return (problem(412, 'stale-version'), true);
    confirmed.set(lesson.id, {by: members[reader].id, at: new Date().toISOString()});
    emit('lesson.confirmed', `lesson:${lesson.id}`, lesson.scope.project ?? 'prj_payments');
    return (json(200, find(lesson.id)), true);
  }
  return false;
};

export default lessons;
