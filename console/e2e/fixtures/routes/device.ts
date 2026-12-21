import type {DeviceApprovalView} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {LOCKED, USED, deviceRequests} from '../worlds/device.ts';
import {NOW, members, type Person, type World} from '../world.ts';

let requests: Map<string, DeviceApprovalView> = deviceRequests('lea');
const answered = new Set<string>();

export function reset(reader: Person, _scenario: Scenario, _world: World): void {
  requests = deviceRequests(reader);
  answered.clear();
}

/** GET /v1/auth/device/requests/{userCode} and POST /v1/auth/device/approve (RFC 8628, ADR 0024). */
const device: RouteModule = async ({path, method, json, problem, body, reader, freshAdmin, response}) => {
  const view = /^\/v1\/auth\/device\/requests\/([^/]+)$/.exec(path);
  if (view && method === 'GET') {
    const code = view[1].toUpperCase();
    if (LOCKED.has(code)) return (problem(429, 'rate-limited', {retry_after: 600}), true);
    if (USED.has(code) || answered.has(code)) return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    const found = requests.get(code);
    return found ? (json(200, found), true) : (problem(404, 'not-found'), true);
  }
  if (path === '/v1/auth/device/approve' && method === 'POST') {
    const input = await body();
    const code = String(input['user_code'] ?? '').toUpperCase();
    const found = requests.get(code);
    if (!found) return (problem(404, 'not-found'), true);
    if (answered.has(code)) return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    // The fixture's clock stands at NOW, as the console's server clock does.
    if (Date.parse(found.expires_at) <= NOW.getTime()) return (problem(400, 'expired-token'), true);
    if (input['approve'] === true && found.purpose === 'admin') {
      if (members[reader].org_role !== 'admin') return (problem(403, 'forbidden'), true);
      if (!freshAdmin) return (problem(403, 'recent-sign-in-required'), true);
    }
    answered.add(code);
    response.writeHead(204);
    response.end();
    return true;
  }
  return false;
};

export default device;
