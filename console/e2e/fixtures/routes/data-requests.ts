import type {DataRequest} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {buildDataRequests} from '../worlds/data-requests.ts';
import {at, members, ref, type Person} from '../world.ts';

let requests: DataRequest[] = buildDataRequests('lea');
let current: Person = 'lea';
const links = new Map<string, string>();

export function reset(reader: Person, scenario: Scenario): void {
  current = reader;
  requests = scenario === 'empty' || scenario === 'new-org' ? [] : buildDataRequests(reader);
  links.clear();
}

/** GET and POST /v1/data-requests, approve, the one-time link and the artifact (D55, ADR 0025). */
const dataRequests: RouteModule = async ({path, method, url, json, problem, body, scenario, freshAdmin, reader}) => {
  if (!path.startsWith('/v1/data-requests')) return false;
  if (reader !== current) reset(reader, scenario);
  if (path === '/v1/data-requests' && method === 'GET') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    const visible = members[reader].org_role === 'admin' ? requests : requests.filter((one) => one.member.id === members[reader].id);
    json(200, {items: visible, next_cursor: null});
    return true;
  }
  if (path === '/v1/data-requests' && method === 'POST') {
    const input = await body();
    const created: DataRequest = {
      id: `dtr_${requests.length + 1}`,
      kind: input['kind'] === 'erasure' ? 'erasure' : 'export',
      member: ref(reader),
      state: input['kind'] === 'erasure' ? 'requested' : 'running',
      due_at: input['kind'] === 'erasure' ? '2027-01-20T09:00:00Z' : at(60),
      created_at: new Date().toISOString(),
    };
    requests.unshift(created);
    json(201, created);
    return true;
  }
  const match = /^\/v1\/data-requests\/([^/:]+)(:approve|:link|\/artifact)?$/.exec(path);
  if (!match) return false;
  const request = requests.find((one) => one.id === match[1]);
  if (!request) return (problem(404, 'not-found'), true);
  switch (match[2]) {
    case ':approve': {
      if (members[reader].org_role !== 'admin') return (problem(403, 'forbidden'), true);
      if (!freshAdmin) return (problem(403, 'recent-sign-in-required'), true);
      const input = await body();
      request.state = input['approve'] === true ? 'approved' : 'refused';
      json(200, request);
      return true;
    }
    case ':link': {
      if (request.member.id !== members[reader].id) return (problem(403, 'forbidden'), true);
      if (request.state !== 'completed' || request.downloaded_at) return (problem(404, 'not-found'), true);
      const reference = 'r'.repeat(43);
      links.set(reference, request.id);
      json(200, {url: `/v1/data-requests/${request.id}/artifact?ref=${reference}`, expires_at: at(5)});
      return true;
    }
    case '/artifact': {
      const reference = url.searchParams.get('ref') ?? '';
      if (links.get(reference) !== request.id) return (problem(404, 'not-found'), true);
      links.delete(reference);
      request.downloaded_at = new Date().toISOString();
      json(200, {member: ref(reader), generated_at: new Date().toISOString(), note: 'fixture export'});
      return true;
    }
    default:
      json(200, request);
      return true;
  }
};

export default dataRequests;
