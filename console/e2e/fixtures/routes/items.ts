// Work items for the fixture world: lists with the filters of listItems, one item with its children, blockers,
// comments (mentions resolved by handle, as the server does), changelog, activities, results and time, labels,
// watching, and the members a comment can mention.
import type {Comment, WorkItem} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {members, ref, teams, type Person} from '../world.ts';
import {buildItemsWorld, itemTime, itemsState, launchItem, readerTime, spentMinutes} from '../worlds/items.ts';
import {workState} from '../worlds/work.ts';

/** An item by id: Payments' items, or a card of the EU fee launch board opened as its item page. */
function itemById(id: string): WorkItem | undefined {
  const found = itemsState.world.items.find((one) => one.id === id);
  if (found) return found;
  const card = workState.cards.find((one) => one.id === id);
  return card ? launchItem(card) : undefined;
}

export function reset(_reader: Person, _scenario: Scenario): void {
  itemsState.world = buildItemsWorld();
  itemsState.watching = new Set();
}

const handle = (name: string) =>
  name
    .normalize('NFC')
    .toLocaleLowerCase('en-US')
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-+|-+$/g, '');

/** Resolves @handles of active members and teams, as CommentWrite describes; others stay plain text. */
function resolveMentions(text: string): Comment['mentions'] {
  const out: NonNullable<Comment['mentions']> = [];
  for (const [, word] of text.matchAll(/(?:^|[^\p{L}\p{N}@._-])@([\p{L}\p{N}]+(?:-[\p{L}\p{N}]+)*)/gu)) {
    const person = Object.values(members).find((member) => handle(member.display_name) === word);
    const team = teams.find((one) => handle(one.name) === word);
    if (person) out.push({member: {id: person.id, display_name: person.display_name}});
    else if (team) out.push({team: team.name});
  }
  return out;
}

const PAGE = 50;

const items: RouteModule = async (context) => {
  const {path, method, url, json, problem, scenario, reader, emit} = context;
  const world = itemsState.world;
  // An item as the reader reads it: whether they watch it, and the time spent on it they may see.
  const withWatching = (item: WorkItem): WorkItem => ({...item, watching: itemsState.watching.has(item.id), spent_minutes: spentMinutes(world, item.id, reader)});

  if (path === '/v1/labels' && method === 'GET') {
    json(200, {items: world.labels, next_cursor: null});
    return true;
  }
  if (path === '/v1/members' && method === 'GET') {
    const query = (url.searchParams.get('q') ?? '').toLowerCase();
    const found = Object.values(members).filter((member) => !query || member.display_name.toLowerCase().includes(query) || handle(member.display_name).includes(query));
    json(200, {items: found, next_cursor: null});
    return true;
  }
  if (path === '/v1/items' && method === 'GET') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    if (scenario === 'denied') return (problem(403, 'forbidden'), true);
    if (scenario === 'slow') await new Promise((resolve) => setTimeout(resolve, 15_000));
    const params = url.searchParams;
    let list = scenario === 'empty' || scenario === 'new-org' ? [] : world.items;
    // My work reads every project: EU fee launch's work lives on its board.
    if (params.get('responsible') && !params.get('project') && list.length) {
      const known = new Set(list.map((item) => item.id));
      list = [...list, ...workState.cards.filter((card) => !known.has(card.id)).map(launchItem)];
    }
    const filters: [string, (item: WorkItem, value: string) => boolean][] = [
      ['project', (item, value) => item.project?.id === value],
      ['bucket', (item, value) => item.bucket === value && item.state !== 'done' && item.state !== 'canceled'],
      ['state', (item, value) => item.state === value],
      ['type', (item, value) => item.type === value],
      ['label', (item, value) => (item.labels ?? []).includes(value)],
      ['assignee', (item, value) => item.assignee?.member?.id === (value === 'me' ? members[reader].id : value)],
      ['blocked', (item, value) => (value === 'true' ? (item.blocked_by_open?.length ?? 0) > 0 || item.state === 'blocked' : true)],
      ['parent', (item, value) => item.parent === value],
      // The reader and their agents, a member, an agent, a team, or nobody (listItems' responsible).
      ['responsible', (item, value) => (value === 'unassigned' ? !item.assignee : value === 'me' ? item.assignee?.member?.id === members[reader].id && !item.assignee?.team : [item.assignee?.member?.id, item.assignee?.agent?.id, item.assignee?.team?.id].includes(value))],
      ['open', (item, value) => (value === 'true' ? item.state !== 'done' && item.state !== 'canceled' : true)],
    ];
    for (const [name, keep] of filters) {
      const value = params.get(name);
      if (value) list = list.filter((item) => keep(item, value));
    }
    const offset = Number(params.get('cursor') ?? 0);
    const limit = Number(params.get('limit') ?? PAGE);
    const page = list.slice(offset, offset + limit);
    json(200, {items: page.map(withWatching), next_cursor: offset + limit < list.length ? String(offset + limit) : null});
    return true;
  }
  const match = /^\/v1\/items\/([^/]+)(\/children|\/dependencies|\/comments|\/changelog|\/watchers\/me)?$/.exec(path);
  if (match) {
    const item = itemById(match[1]);
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    if (scenario === 'denied') return (problem(403, 'forbidden'), true);
    if (!item) return (problem(404, 'not-found'), true);
    switch (match[2]) {
      case undefined:
        if (method !== 'GET') return false;
        json(200, withWatching(item), {ETag: `"${item.version}"`});
        return true;
      case '/children':
        json(200, {items: world.items.filter((one) => one.parent === item.id).map(withWatching), next_cursor: null});
        return true;
      case '/dependencies':
        json(200, world.dependencies.filter((dependency) => dependency.blocked === item.id));
        return true;
      case '/changelog':
        json(200, {items: world.changelog.get(item.id) ?? [], next_cursor: null});
        return true;
      case '/watchers/me':
        if (method === 'PUT') itemsState.watching.add(item.id);
        else if (method === 'DELETE') itemsState.watching.delete(item.id);
        else return false;
        context.response.writeHead(204);
        context.response.end();
        return true;
      case '/comments': {
        if (method === 'GET') {
          json(200, {items: world.comments.filter((comment) => comment.item === item.id), next_cursor: null});
          return true;
        }
        if (method !== 'POST') return false;
        const input = await context.body();
        const text = typeof input['text'] === 'string' ? input['text'] : '';
        if (!text.trim() || text.length > 10_000) return (problem(422, 'validation', {errors: [{pointer: '/text', message: 'Write 1 to 10,000 characters.'}]}), true);
        const comment: Comment = {
          id: `cmt_${world.comments.length + 1}`,
          item: item.id,
          text: {text, author: ref(reader)},
          attribution: {member: ref(reader), agent: null, device: {name: 'console', kind: 'web_console'}, session: null, trust: 'console', at: new Date().toISOString()},
          mentions: resolveMentions(text),
          created_at: new Date().toISOString(),
          deleted: false,
          version: 1,
        };
        world.comments.push(comment);
        emit('comment.added', `comment:${comment.id}`, item.project?.id ?? null);
        json(201, comment);
        return true;
      }
    }
  }
  const comment = /^\/v1\/comments\/([^/]+)$/.exec(path);
  if (comment && (method === 'PATCH' || method === 'DELETE')) {
    const found = world.comments.find((one) => one.id === comment[1]);
    if (!found) return (problem(404, 'not-found'), true);
    if (found.text.author?.id !== members[reader].id) return (problem(403, 'forbidden'), true);
    if (method === 'DELETE') {
      found.deleted = true;
      found.text = {text: '', author: found.text.author};
      found.version += 1;
      emit('comment.deleted', `comment:${found.id}`, 'prj_payments');
      context.response.writeHead(204);
      context.response.end();
      return true;
    }
    const input = await context.body();
    const text = typeof input['text'] === 'string' ? input['text'] : '';
    if (input['base_version'] !== undefined && input['base_version'] !== found.version) return (problem(412, 'stale-version', {current: found as never}), true);
    found.text = {text, author: found.text.author};
    found.mentions = resolveMentions(text);
    found.edited_at = new Date().toISOString();
    found.version += 1;
    emit('comment.edited', `comment:${found.id}`, 'prj_payments');
    json(200, found);
    return true;
  }
  if (path === '/v1/activities' && method === 'GET') {
    const item = url.searchParams.get('item');
    json(200, {items: world.activities.filter((activity) => !item || activity.item === item), next_cursor: null});
    return true;
  }
  if (path === '/v1/results' && method === 'GET') {
    const item = url.searchParams.get('item');
    const project = url.searchParams.get('project');
    json(200, {items: world.results.filter((result) => (!item || result.item === item) && (!project || result.project === project)), next_cursor: null});
    return true;
  }
  if (path === '/v1/accounting/time' && method === 'GET') {
    const scope = url.searchParams.get('scope');
    const id = url.searchParams.get('id') ?? '';
    if (scope === 'item') json(200, itemTime(world, id));
    else if (scope === 'member' && (id === 'me' || id === members[reader].id)) json(200, readerTime(world, reader));
    else problem(403, 'forbidden');
    return true;
  }
  return false;
};

export default items;
