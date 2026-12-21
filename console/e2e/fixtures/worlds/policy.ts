import type {Policy} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {World} from '../world.ts';
import {ref} from '../world.ts';

/** Earlier versions of each project's policy, newest last, from the world's current policies. */
export function buildPolicyVersions(world: World): Map<string, Policy[]> {
  const versions = new Map<string, Policy[]>();
  for (const [projectId, current] of world.policies) {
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
