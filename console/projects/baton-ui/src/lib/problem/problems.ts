import type {Claim, Problem, ProblemType} from '../api';
import {agentOnDevice} from '../attribution/agents';
import {absoluteTime} from '../time/format';
import {firstName} from '../text/words';

/** What a sentence may name, when the screen knows it. */
export interface ProblemContext {
  /** The project's name: "Payments". */
  readonly project?: string;
  /** The organization's name: "Acme". */
  readonly organization?: string;
  /** The kind of source the claim is in: a watched folder's root reads "the whole folder", a git source's "the whole repository". */
  readonly sourceKind?: NonNullable<Claim['source']>['kind'];
  /** A maintainer of the project to ask, by name: "Lea Park". */
  readonly maintainer?: string;
  readonly now?: Date;
  readonly zone?: string;
}

/** The slug of a problem: its `slug` member, or the last segment of its `type` URI. */
export function problemSlug(problem: Pick<Problem, 'type' | 'slug'>): ProblemType | string {
  if (problem.slug) return problem.slug;
  const segments = problem.type.split('/');
  return segments[segments.length - 1] || problem.type;
}

/**
 * The console's one sentence per problem type (console.md, "Errors"). The server's `detail` is not shown as is:
 * the sentence names the holder, the project or the retry time from the problem's own members.
 */
export function problemSentence(problem: Problem, context: ProblemContext = {}): string {
  const project = context.project ?? 'this project';
  const organization = context.organization ?? 'your organization';
  const now = context.now ?? new Date();
  const zone = context.zone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
  const holder = problem.holder?.member?.display_name;
  const conflict = problem.conflicts?.[0];
  switch (problemSlug(problem)) {
    case 'unauthorized':
    case 'token-expired':
      return 'Your session ended. Sign in again to continue.';
    case 'forbidden':
    case 'insufficient-scope':
      // A page of the organization (Your data, members, devices) has no project: its admins decide there.
      if (!context.project && context.organization) return `You cannot do this in ${organization}. Ask an admin of ${organization}.`;
      return `You cannot do this in ${project}. Ask a maintainer of ${project}.`;
    case 'not-found':
      return 'This no longer exists, or you cannot see it.';
    case 'invalid-pattern':
    case 'invalid-path':
      return 'Use literal names, * inside a name or ** across folders. ? [ ] { } and \\ are not allowed.';
    case 'claim-conflict': {
      if (!conflict) return 'Someone else holds this now.';
      const name = conflict.holder.member?.display_name ?? 'someone';
      const where = agentOnDevice(conflict.holder.agent, conflict.holder.device);
      const until = absoluteTime(new Date(conflict.lease_end.at), now, zone);
      return `${conflict.patterns.join(', ')} is held by ${name} (${where}) until ${until}.`;
    }
    case 'queue-full':
      return '50 requests already wait for this. Try again later or ask the holder directly.';
    case 'claim-no-longer-held':
      return holder ? `This claim ended before your action: ${firstName(holder)} released it.` : 'This claim ended before your action.';
    case 'confirmation-required':
      return holder ? `${firstName(holder)}’s session is active. Confirm to go ahead.` : 'The holder’s session is active. Confirm to go ahead.';
    case 'transition-not-allowed': {
      const state = problem.claim_state;
      return state ? `This is ${state} now, so it cannot change this way.` : 'This changed state meanwhile, so it cannot change this way.';
    }
    case 'stale-version':
    case 'precondition-required':
      return 'Someone changed this while you were reading. Here is the current version.';
    case 'reason-required':
      return 'Write a reason of at least 10 characters.';
    case 'item-locked':
      return holder ? `${holder} holds the lock on this item; you can still comment.` : 'Someone holds the lock on this item; you can still comment.';
    case 'work-in-progress':
      // Work someone is doing changes hands only by a handoff (R54.7); the board's words (console.md, Work board).
      return `${holder ?? 'Someone'} is working on it: ask for a handoff instead.`;
    case 'self-approval':
      return 'You cannot approve work done on your own behalf. Ask another maintainer.';
    case 'archived-project':
      return `${project} is archived: it takes no new claims or changes.`;
    case 'root-claim-needs-maintainer': {
      // Maintainers and organization admins may claim a source's root (claims.py); a kind not known reads "source".
      const whole = context.sourceKind === 'folder' ? 'folder' : context.sourceKind === 'git' ? 'repository' : 'source';
      return `Claiming the whole ${whole} needs a maintainer of ${project} or an admin, because ${project} stops conflicting edits. Claim the part you work on, or ask ${context.maintainer ?? 'a maintainer'}.`;
    }
    case 'carried-elsewhere':
      return 'This claim is already in another handoff.';
    case 'already-accepted':
      return holder ? `${holder} accepted it already.` : 'Someone accepted it already.';
    case 'surface-disabled':
      return `Claude connectors are off for ${organization}. Ask an admin to turn them on.`;
    case 'rate-limited':
      return `Too many requests. Try again in ${problem.retry_after ?? 20} seconds.`;
    case 'unavailable':
      // The server answers an unexpected error as unavailable with status 500. Read-only is not what happened, so
      // the reader gets the generic sentence and Copy details for their admin.
      if (problem.status === 500) return genericSentence(problem);
      return 'baton is read-only right now. Your change was not saved; try again in a moment.';
    case 'legal-hold':
      return `${organization} is under a legal hold, so this cannot be removed now.`;
    case 'device-revoked':
      return 'This device was revoked.';
    case 'membership-inactive':
      return `Your membership of ${organization} is not active.`;
    case 'expired-token':
      return 'This code expired. Run baton login again.';
    case 'access-denied':
      return 'This sign-in was denied.';
    default:
      return genericSentence(problem);
  }
}

/** The problem type each status means by itself in baton's contract: a status with several, such as 409, has none. */
const STATUS_MEANS: Readonly<Partial<Record<number, ProblemType>>> = {401: 'unauthorized', 403: 'forbidden', 404: 'not-found', 412: 'stale-version', 428: 'precondition-required', 429: 'rate-limited'};

/**
 * The sentence for an answer with no problem detail (an empty body, or a proxy's own page) whose status has one
 * meaning; null for any other status, where the screen's own sentence stands. A version refusal brings no current
 * version to show, so it offers a reload; a rate limit names no wait it does not know.
 */
export function statusSentence(status: number, context: ProblemContext = {}): string | null {
  const slug = STATUS_MEANS[status];
  switch (slug) {
    case undefined:
      return null;
    case 'stale-version':
    case 'precondition-required':
      return 'Someone changed this while you were reading. Reload the page to see the current version.';
    case 'rate-limited':
      return 'Too many requests. Try again in a moment.';
    default:
      return problemSentence({type: slug, title: slug, status}, context);
  }
}

function genericSentence(problem: Problem): string {
  return `baton could not do this (${problemSlug(problem)}). Try again; if it keeps failing, copy the details for your admin.`;
}

/** The details an admin needs from a failure the console has no sentence for: never a token, never a body. */
export function problemDetails(problem: Problem, at: Date, requestId?: string | null): string {
  return [`type: ${problemSlug(problem)}`, `status: ${problem.status}`, `time: ${at.toISOString()}`, requestId ? `request: ${requestId}` : null]
    .filter(Boolean)
    .join('\n');
}

/** Whether the console has a sentence of its own for this problem, or shows the generic one with Copy details. */
export function isKnownProblem(problem: Problem): boolean {
  return !problemSentence(problem).startsWith('baton could not do this (');
}
