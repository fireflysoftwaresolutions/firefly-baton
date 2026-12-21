import type {Device, Token} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {buildDevices, buildTokens} from '../worlds/devices.ts';
import {at, members, type Person, type World} from '../world.ts';

let devices: Device[] = buildDevices();
let tokens: Token[] = buildTokens();

export function reset(_reader: Person, scenario: Scenario, _world: World): void {
  devices = scenario === 'empty' ? [] : buildDevices();
  tokens = scenario === 'empty' ? [] : buildTokens();
}

/** Devices, their tokens, revocation, rename and the connector token (D45, ADR 0024). */
const devicesRoute: RouteModule = async ({path, method, url, json, problem, body, reader, world, freshAdmin, emit}) => {
  const me = members[reader].id;
  const admin = members[reader].org_role === 'admin';
  const mine = (device: Device) => device.member?.id === me;
  if (path === '/v1/devices' && method === 'GET') {
    const member = url.searchParams.get('member');
    if (member === 'me' || !admin) return (json(200, {items: devices.filter(mine), next_cursor: null}), true);
    return (json(200, {items: member ? devices.filter((device) => device.member?.id === member) : devices, next_cursor: null}), true);
  }
  if (path === '/v1/tokens' && method === 'GET') {
    const visible = admin ? tokens : tokens.filter((token) => devices.some((device) => device.id === token.device && mine(device)));
    return (json(200, {items: visible, next_cursor: null}), true);
  }
  if (path === '/v1/connector-tokens' && method === 'POST') {
    const input = await body();
    const scopes = (input['scopes'] as Token['scopes']) ?? [];
    if (scopes.some((scope) => scope === 'admin' || scope === 'import' || scope === 'journal:export')) return (problem(422, 'validation'), true);
    let connector = devices.find((device) => mine(device) && device.kind === 'connector' && device.status === 'active');
    if (!connector) {
      connector = {id: `dev_connector_${devices.length}`, member: {id: me, display_name: members[reader].display_name}, kind: 'connector', name: String(input['name'] ?? 'Claude'), platform: 'connector', connector_host: 'header token', status: 'active', created_at: new Date().toISOString(), version: 1};
      devices.push(connector);
    }
    const info: Token = {id: `tok_connector_${tokens.length}`, kind: 'connector', scopes, device: connector.id, created_at: new Date().toISOString(), expires_at: at(30 * 24 * 60)};
    tokens.push(info);
    return (json(201, {token: `btn_con_${'x'.repeat(40)}`, token_info: info}), true);
  }
  const deviceMatch = /^\/v1\/devices\/([^/:]+)(:revoke)?$/.exec(path);
  if (deviceMatch) {
    const device = devices.find((one) => one.id === deviceMatch[1]);
    if (!device) return (problem(404, 'not-found'), true);
    if (!mine(device) && !admin) return (problem(403, 'forbidden'), true);
    if (!mine(device) && method !== 'GET' && !freshAdmin) return (problem(403, 'recent-sign-in-required'), true);
    if (method === 'GET') return (json(200, device), true);
    const input = await body();
    if (method === 'PATCH') {
      device.name = String(input['name'] ?? device.name);
      device.version += 1;
      return (json(200, device), true);
    }
    if (String(input['reason'] ?? '').trim().length < 1) return (problem(422, 'reason-required'), true);
    device.status = input['lost'] === true ? 'lost' : 'revoked';
    for (const token of tokens.filter((one) => one.device === device.id)) token.revoked_at = new Date().toISOString();
    for (const session of world.sessions.filter((one) => one.device.id === device.id && one.state !== 'ended')) session.state = 'ended';
    emit('device.revoked', `device:${device.id}`, null);
    return (json(200, device), true);
  }
  const tokenMatch = /^\/v1\/tokens\/([^/:]+):revoke$/.exec(path);
  if (tokenMatch && method === 'POST') {
    const token = tokens.find((one) => one.id === tokenMatch[1]);
    const device = devices.find((one) => one.id === token?.device);
    if (!token || !device) return (problem(404, 'not-found'), true);
    if (!mine(device) && !admin) return (problem(403, 'forbidden'), true);
    if (!mine(device) && !freshAdmin) return (problem(403, 'recent-sign-in-required'), true);
    token.revoked_at = new Date().toISOString();
    return (json(200, token), true);
  }
  return false;
};

export default devicesRoute;
