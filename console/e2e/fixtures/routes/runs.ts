// Runs for the fixture world: the project's runs (listRuns with its project, item, step and state filters), the results of
// the EU fee benchmarks run, and, in the run-approval scenario, Lea's approval of its last step in her inbox. getRun
// is answered by assignments.ts, which holds who has each step. Test data only.
import type {RouteModule, Scenario} from '../server.ts';
import type {Person, World} from '../world.ts';
import {itemsState} from '../worlds/items.ts';
import {planWorkState, runOf} from '../worlds/plan-work.ts';
import {BENCHMARKS_RUN, momentOf, runResults, stepApproval} from '../worlds/runs.ts';

const CAPS_RUN = 'run_01jfb0q4z6x8n2m4k6h8g0f2c2';

export function reset(reader: Person, scenario: Scenario, core: World): void {
  const moment = momentOf(scenario);
  if (scenario === 'empty' || scenario === 'new-org') return;
  itemsState.world.results.push(...runResults(moment));
  if (moment !== 'approval' || reader !== 'lea') return;
  // At this moment the run's last step waits for Lea, so the old result approval of step 5 is gone from her inbox.
  const old = core.inbox.findIndex((one) => one.id === 'inb_eu_approval');
  if (old >= 0) core.inbox.splice(old, 1);
  const {item, request} = stepApproval();
  core.inbox.push(item);
  core.requests.push(request);
}

const runs: RouteModule = async ({path, method, url, json, problem, scenario}) => {
  if (method !== 'GET') return false;
  if (path === '/v1/runs') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    if (scenario === 'denied') return (problem(403, 'forbidden'), true);
    if (scenario === 'slow') await new Promise((resolve) => setTimeout(resolve, 15_000));
    const project = url.searchParams.get('project');
    const step = url.searchParams.get('step');
    const state = url.searchParams.get('state');
    const item = url.searchParams.get('item');
    // listRuns' order (x-baton-sort): the newest start first, the id last.
    const items = [BENCHMARKS_RUN, CAPS_RUN]
      .map((id) => runOf(planWorkState.world, id))
      .filter((run): run is NonNullable<typeof run> => !!run)
      .filter((run) => (!project || run.project === project) && (!item || run.item === item) && (!state || run.state === state) && (!step || run.steps.some((one) => one.id === step)))
      .sort((a, b) => b.started_at.localeCompare(a.started_at) || a.id.localeCompare(b.id));
    return (json(200, {items, next_cursor: null}), true);
  }
  const result = /^\/v1\/results\/(res_[0-9a-z]+)$/.exec(path);
  if (result) {
    const found = itemsState.world.results.find((one) => one.id === result[1]);
    return found ? (json(200, found), true) : false;
  }
  return false;
};

export default runs;
