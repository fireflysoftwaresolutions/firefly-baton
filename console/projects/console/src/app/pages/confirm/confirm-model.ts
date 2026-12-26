import {agentOnDevice, type DeviceRef, type PersonConfirmationView} from 'baton-ui';

/** A person confirmation's id as the contract writes it (PersonConfirmationView.id). */
const CONFIRMATION_ID = /^pcf_[0-9a-hjkmnp-tv-z]{26}$/;

export function isConfirmationId(id: string | null | undefined): boolean {
  return !!id && CONFIRMATION_ID.test(id);
}

/** The writes a device token makes only with a person confirmation (ADR 0047), by operationId. */
const OPERATIONS: Record<string, string> = {
  addAwayPeriod: 'Add an away period',
  addPlanWork: 'Add work to a plan',
  addSteps: 'Add steps to a run',
  answerRequest: 'Answer a request to take work',
  applyDistribution: 'Apply a plan’s distribution',
  approvePlan: 'Approve a plan',
  approveResult: 'Approve a result',
  approveStep: 'Approve a step',
  deleteProjectGrant: 'Remove someone’s role in a project',
  rejectResult: 'Reject a result',
  archiveProject: 'Archive a project',
  assignItem: 'Assign a work item',
  assignStep: 'Assign a step',
  createMilestone: 'Add a milestone',
  createProject: 'Create a project',
  declineRequest: 'Decline a request to take work',
  delegateItem: 'Delegate a work item',
  moveItem: 'Move a work item on the board',
  putBoardLimits: 'Set the board’s limits',
  reassignStep: 'Reassign a step',
  removeAwayPeriod: 'Remove an away period',
  removePlanWork: 'Remove work from a plan',
  setMemberWork: 'Set capacity and skills',
  takeInboxItem: 'Take work from the inbox',
  takeItem: 'Take a work item',
  takeStep: 'Take a step',
  transitionMilestone: 'Close, cancel or reopen a milestone',
  unarchiveProject: 'Bring back an archived project',
  updateAgent: 'Change an agent',
  updateItem: 'Change a work item',
  updateMilestone: 'Change a milestone',
  updatePlanSettings: 'Change a plan’s settings',
  updateProject: 'Change a project',
  updateStep: 'Change a step',
};

/** "applyDistribution" → "Apply a plan’s distribution"; an operation this console does not know yet by its parts. */
export function operationWords(operation: string): string {
  const known = OPERATIONS[operation];
  if (known) return known;
  const words = operation.replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export type ConfirmationState = PersonConfirmationView['state'];

/** The state the reader sees: a pending confirmation past its end is expired, as the server will say on Approve. */
export function visibleState(view: Pick<PersonConfirmationView, 'state' | 'expires_at'>, now: Date): ConfirmationState {
  if (view.state === 'pending' && Date.parse(view.expires_at) <= now.getTime()) return 'expired';
  return view.state;
}

/**
 * Who asks, person first (DESIGN.md, People, agents and teams): "Lea Park · baton CLI on lea-mbp". The device token
 * asked, so baton knows the device and the person, not which agent ran the command, if any: no host kind, the CLI by
 * name.
 */
export function askedBy(person: string, device: DeviceRef): string {
  return `${person} · ${agentOnDevice({host_kind: '', label: 'baton CLI'}, device)}`;
}

export interface ConfirmWords {
  readonly question: string;
  /** What the device asks, then the action: "…asks to give this verdict as you. Confirm only if you ran the command." */
  readonly asks: string;
  readonly approve: string;
  readonly approving: string;
  readonly approved: string;
}

/** The verdicts a device asks its person to give (M1824): the request itself approves or rejects. */
const VERDICTS = new Set(['approvePlan', 'approveStep', 'approveResult', 'rejectResult']);

/**
 * The page's question and buttons for one request. A verdict is confirmed, not approved, so that answering a request
 * to reject a result never reads as approving it.
 */
export function confirmWords(operation: string): ConfirmWords {
  if (VERDICTS.has(operation)) return {question: 'Give this verdict as you?', asks: 'asks to give this verdict as you. Confirm', approve: 'Confirm', approving: 'Confirming…', approved: 'Verdict confirmed'};
  return {question: 'Approve this change?', asks: 'asks to make this change as you. Approve', approve: 'Approve', approving: 'Approving…', approved: 'Change approved'};
}
