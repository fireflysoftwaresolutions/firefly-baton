// Plans for the fixture world: the list with its filters, one plan at its current or a past version, its revisions
// and anchors, and the journal's body-drift entries (R26.6).
import type {Plan} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import type {Person} from '../world.ts';
import {buildPlansWorld, plansState} from '../worlds/plans.ts';

export function reset(_reader: Person, _scenario: Scenario): void {
  plansState.world = buildPlansWorld();
}

const plans: RouteModule = async ({path, method, url, json, problem, scenario}) => {
  if (method !== 'GET') return false;
  const world = plansState.world;
  if (path === '/v1/journal/entries' && url.searchParams.get('type') === 'plan.body_drift_detected') {
    const project = url.searchParams.get('project');
    json(200, {items: world.drift.filter((entry) => !project || entry.project === project), next_cursor: null});
    return true;
  }
  if (path === '/v1/plans') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    if (scenario === 'denied') return (problem(403, 'forbidden'), true);
    if (scenario === 'slow') await new Promise((resolve) => setTimeout(resolve, 15_000));
    let list: Plan[] = scenario === 'empty' || scenario === 'new-org' ? [] : world.plans;
    const project = url.searchParams.get('project');
    const kind = url.searchParams.get('kind');
    const state = url.searchParams.get('state');
    if (project) list = list.filter((plan) => plan.project === project);
    if (kind) list = list.filter((plan) => plan.kind === kind);
    if (state) list = list.filter((plan) => plan.state === state);
    json(200, {items: list.map((plan) => ({...plan, body: null})), next_cursor: null});
    return true;
  }
  const match = /^\/v1\/plans\/([^/:]+)(\/revisions|\/anchors)?$/.exec(path);
  if (!match) return false;
  if (scenario === 'error') return (problem(500, 'unavailable'), true);
  if (scenario === 'denied') return (problem(403, 'forbidden'), true);
  const plan = world.plans.find((one) => one.id === match[1]);
  if (!plan) return (problem(404, 'not-found'), true);
  if (match[2] === '/revisions') {
    json(200, {items: world.revisions.get(plan.id) ?? [], next_cursor: null});
    return true;
  }
  if (match[2] === '/anchors') {
    json(200, world.anchors.get(plan.id) ?? []);
    return true;
  }
  const asked = Number(url.searchParams.get('version') ?? plan.version);
  const body = world.bodies.get(plan.id)?.get(asked);
  if (!body) return (problem(404, 'not-found'), true);
  const revision = world.revisions.get(plan.id)?.find((one) => one.version === asked);
  json(200, {...plan, version: asked, sha256: revision?.sha256 ?? plan.sha256, body: {text: body, author: plan.body?.author ?? null}});
  return true;
};

export default plans;
