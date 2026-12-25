import type {AgentRef} from '../api';

/**
 * Whether the record is the person herself, her console sign-in or her CLI outside an agent (host_kind direct, D726):
 * never an agent, so no list counts or offers it. A session takes its agent's host kind, so a session answers too.
 *
 * It has a module of its own because the start-up Directory needs it (baton-ui/core): beside the agent names in
 * agents.ts, it would bring their host tables into the console's first bundle.
 */
export function isDirect(record: Pick<AgentRef, 'host_kind'> | null | undefined): boolean {
  return record?.host_kind === 'direct';
}
