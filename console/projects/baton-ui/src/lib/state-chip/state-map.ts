import type {StateGroup} from '../../brand/states';
import type {Trust} from '../api';

/** A chip for a record's state: the brand group and state, and a label when the state borrows a group's hue. */
export interface ChipState {
  readonly group: StateGroup;
  readonly state: string;
  readonly label?: string;
}

const ITEM: Record<string, string> = {
  backlog: 'backlog',
  ready: 'ready',
  in_progress: 'inProgress',
  blocked: 'blocked',
  in_review: 'inReview',
  done: 'done',
  canceled: 'canceled',
};
const ACTIVITY: Record<string, ChipState> = {
  running: {group: 'items', state: 'inProgress', label: 'Running'},
  paused: {group: 'projects', state: 'paused', label: 'Paused'},
  succeeded: {group: 'items', state: 'done', label: 'Succeeded'},
  failed: {group: 'results', state: 'failed'},
  abandoned: {group: 'items', state: 'canceled', label: 'Abandoned'},
};
const SESSION: Record<string, ChipState> = {
  active: {group: 'sessions', state: 'active'},
  idle: {group: 'sessions', state: 'idle'},
  stale: {group: 'sessions', state: 'stale'},
  ended: {group: 'claims', state: 'expired', label: 'Ended'},
};
const camel = (value: string) => value.replace(/_([a-z])/g, (_, letter: string) => letter.toUpperCase());

/** The chip of a record's state by the kind of record, or null when the state has no chip. */
export function chipFor(kind: string, state: string | null | undefined): ChipState | null {
  if (!state) return null;
  switch (kind) {
    case 'item':
      return ITEM[state] ? {group: 'items', state: ITEM[state]} : null;
    case 'activity':
    case 'step':
    case 'run':
      return ACTIVITY[state] ?? null;
    case 'session':
      return SESSION[state] ?? null;
    case 'result':
    case 'commit':
    case 'check':
    case 'release':
    case 'deployment':
      return ['recorded', 'passed', 'partial', 'failed', 'approved', 'rejected', 'superseded'].includes(state) ? {group: 'results', state} : null;
    case 'plan':
    case 'requirement':
    case 'document':
      return ['draft', 'approved', 'superseded', 'doc'].includes(state) ? {group: 'plans', state} : null;
    case 'handoff':
      return ['proposed', 'acknowledged', 'accepted', 'declined', 'expired', 'withdrawn'].includes(state) ? {group: 'handoffs', state} : null;
    case 'request':
      return ['open', 'answered', 'declined', 'expired', 'withdrawn'].includes(state) ? {group: 'requests', state} : null;
    case 'project':
      return ['active', 'paused', 'blocked', 'done', 'archived'].includes(state) ? {group: 'projects', state} : null;
    case 'data-request':
      return ['requested', 'approved', 'running', 'completed', 'refused', 'failed'].includes(state) ? {group: 'dataRequests', state: camel(state)} : null;
    default:
      return null;
  }
}

/** The trust chip of a journal entry or a session, or null when the reader needs none (system, console). */
export function trustChip(trust: Trust | null | undefined): ChipState | null {
  switch (trust) {
    case 'device_hook':
    case 'git_hook':
      return {group: 'trust', state: 'verifiedHook'};
    case 'cloud_runner':
      return {group: 'trust', state: 'cloudRunner'};
    case 'device_cli':
    case 'mcp_device':
    case 'mcp_connector':
    case 'cloud_reported':
    case 'service':
      return {group: 'trust', state: 'selfReported'};
    case 'replayed':
      return {group: 'trust', state: 'replayed'};
    case 'imported':
      return {group: 'trust', state: 'selfReported', label: 'Imported'};
    default:
      return null;
  }
}
