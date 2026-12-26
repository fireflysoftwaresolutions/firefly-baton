import type {Policy} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {World} from '../world.ts';
import {ref, teams} from '../world.ts';

/** Earlier versions of each project's policy, newest last, from the world's current policies. */
export function buildPolicyVersions(world: World): Map<string, Policy[]> {
  const versions = new Map<string, Policy[]>();
  // EU fee launch leads (D136): version 6 by Lea on Dec 18, its maintainers named from its team's leads.
  const payments = world.policies.get('prj_payments');
  if (payments && !world.policies.has('prj_eu_fee_launch')) {
    const author = {member: ref('lea'), agent: null, device: null, session: null, trust: 'console' as const, at: '2026-12-18T09:00:00Z'};
    world.policies.set('prj_eu_fee_launch', {
      ...payments,
      project: 'prj_eu_fee_launch',
      version: 6,
      overrides: ['wait_minutes'],
      created_at: '2026-12-18T09:00:00Z',
      created_by: author,
      reason: {text: 'Shorter wait for the launch week', author: ref('lea')},
    });
  }
  for (const project of world.projects) {
    if (project.team_leads) continue;
    const team = teams.find((one) => one.id === project.team.id);
    project.team_leads = (team?.members ?? []).filter((one) => one.role === 'lead').map((one) => one.member);
  }
  for (const [projectId, current] of world.policies) {
    if (current.created_by) {
      versions.set(projectId, [{...current, version: current.version - 1, created_at: '2026-12-10T09:00:00Z', reason: {text: 'Longer leases for the migration week.', author: ref('lea')}}, current]);
      continue;
    }
    const author = {member: ref('lea'), agent: null, device: null, session: null, trust: 'console' as const, at: current.created_at};
    const withAuthor: Policy = {...current, created_by: author, reason: {text: 'Advise while the refund work settles.', author: ref('lea')}};
    const earlier: Policy = {
      ...current,
      version: current.version - 1,
      effective: {...current.effective, lease_minutes: 15},
      document: {...current.document, lease_minutes: 15},
      created_at: '2026-12-10T09:00:00Z',
      created_by: author,
      reason: {text: 'Longer leases for the migration week.', author: ref('lea')},
    };
    world.policies.set(projectId, withAuthor);
    versions.set(projectId, [earlier, withAuthor]);
  }
  return versions;
}
