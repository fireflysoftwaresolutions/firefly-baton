import type {Policy, PolicyDocument} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {buildPolicyVersions} from '../worlds/policy.ts';
import {members, ref, type Person, type World} from '../world.ts';

let versions = new Map<string, Policy[]>();
let worldRef: World | null = null;

export function reset(_reader: Person, _scenario: Scenario, world: World): void {
  worldRef = world;
  versions = buildPolicyVersions(world);
}

/** The organization default the projects inherit. */
function defaults(world: World): Policy {
  const any = [...world.policies.values()][0];
  const effective: PolicyDocument = {...any.effective, enforcement: 'advise'};
  return {project: null, version: 3, document: effective, effective, overrides: [], created_at: '2026-12-01T09:00:00Z'};
}

/** PUT a project's policy with If-Match, its versions, and the organization defaults (R8). */
const policy: RouteModule = async ({path, method, request, json, problem, body, reader, world, emit, freshSignIn}) => {
  if (world !== worldRef) reset(reader, 'full', world);
  if (path === '/v1/policy-defaults' && method === 'GET') return (json(200, defaults(world)), true);
  const match = /^\/v1\/projects\/([^/]+)\/policy(\/versions)?$/.exec(path);
  if (!match) return false;
  const current = world.policies.get(match[1]);
  if (!current) return (problem(404, 'not-found'), true);
  if (match[2] && method === 'GET') return (json(200, {items: versions.get(match[1]) ?? [], next_cursor: null}), true);
  if (method !== 'PUT') return false;
  const project = world.projects.find((one) => one.id === match[1]);
  if (project?.your_role !== 'maintainer' && members[reader].org_role !== 'admin') return (problem(403, 'forbidden'), true);
  if (!freshSignIn) return (problem(403, 'recent-sign-in-required'), true);
  const ifMatch = request.headers['if-match'];
  if (!ifMatch) return (problem(428, 'precondition-required'), true);
  if (ifMatch !== `"${current.version}"`) return (problem(412, 'stale-version', {current: current as unknown as Record<string, unknown>}), true);
  const input = await body();
  const reason = String(input['reason'] ?? '');
  if (reason.trim().length < 10) return (problem(422, 'reason-required'), true);
  const document = (input['document'] ?? {}) as Partial<PolicyDocument>;
  const base = defaults(world).effective;
  const saved: Policy = {
    project: match[1],
    version: current.version + 1,
    document: {...base, ...document},
    effective: {...base, ...document},
    overrides: Object.keys(document),
    reason: {text: reason, author: ref(reader)},
    created_at: new Date().toISOString(),
    created_by: {member: ref(reader), agent: null, device: null, session: null, trust: 'console', at: new Date().toISOString()},
  };
  world.policies.set(match[1], saved);
  versions.set(match[1], [...(versions.get(match[1]) ?? []), saved]);
  emit('policy.changed', `project:${match[1]}`, match[1]);
  json(200, saved, {ETag: `"${saved.version}"`});
  return true;
};

export default policy;
