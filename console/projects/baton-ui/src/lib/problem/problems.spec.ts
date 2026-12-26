import type {Problem} from '../api';
import {ana, holder} from '../../../testing';
import {isKnownProblem, problemDetails, problemSentence, problemSlug} from './problems';

const problem = (slug: string, extra: Partial<Problem> = {}): Problem => ({
  type: `https://baton.firefly.dev/problems/${slug}`,
  title: slug,
  status: 409,
  ...extra,
});

describe('problem sentences', () => {
  it('reads the slug from the type URI when the member is absent', () => {
    expect(problemSlug(problem('queue-full'))).toBe('queue-full');
    expect(problemSlug({type: 'about:blank', slug: 'not-found'})).toBe('not-found');
  });

  it('names the holder of a conflict with the agent, device and lease end', () => {
    const sentence = problemSentence(
      problem('claim-conflict', {
        conflicts: [{claim: 'clm_1', holder: holder(ana), mode: 'exclusive', patterns: ['src/api/users.py'], granted_at: '2026-12-21T09:02:00Z', lease_end: {at: '2026-12-21T09:52:00Z', seconds_remaining: 600}, queue_length: 0, overlap: 'certain'}],
      }),
      {now: new Date('2026-12-21T10:42:00+01:00'), zone: 'Europe/Madrid'},
    );
    expect(sentence).toBe('src/api/users.py is held by Ana Ruiz (Claude Code on ana-mbp) until 10:52.');
  });

  it('names the project and the organization where the copy does', () => {
    expect(problemSentence(problem('forbidden', {status: 403}), {project: 'Payments'})).toBe('You cannot do this in Payments. Ask a maintainer of Payments.');
    expect(problemSentence(problem('legal-hold'), {organization: 'Acme'})).toBe('Acme is under a legal hold, so this cannot be removed now.');
  });

  it('names the whole folder, who may claim it, why, and the next step when a claim on a watched folder’s root needs a maintainer', () => {
    expect(problemSentence(problem('root-claim-needs-maintainer', {status: 403}), {sourceKind: 'folder', project: 'Payments', maintainer: 'Lea Park'})).toBe(
      'Claiming the whole folder needs a maintainer of Payments or an admin, because Payments stops conflicting edits. Claim the part you work on, or ask Lea Park.',
    );
  });

  it('names the whole repository when a claim on a git source’s root needs a maintainer', () => {
    expect(problemSentence(problem('root-claim-needs-maintainer', {status: 403}), {sourceKind: 'git', project: 'Payments', maintainer: 'Lea Park'})).toBe(
      'Claiming the whole repository needs a maintainer of Payments or an admin, because Payments stops conflicting edits. Claim the part you work on, or ask Lea Park.',
    );
  });

  it('names a whole source of another kind, or of no known kind, with a neutral word and asks a maintainer when none is named', () => {
    const sentence = 'Claiming the whole source needs a maintainer of this project or an admin, because this project stops conflicting edits. Claim the part you work on, or ask a maintainer.';
    expect(problemSentence(problem('root-claim-needs-maintainer', {status: 403}))).toBe(sentence);
    expect(problemSentence(problem('root-claim-needs-maintainer', {status: 403}), {sourceKind: 'documents'})).toBe(sentence);
  });

  it('names who holds the lock when work in progress refuses to change hands, and points to a handoff', () => {
    const locked = problem('work-in-progress', {holder: {member: {id: 'mbr_ana', display_name: 'Ana Ruiz'}, your_other_session: false}});
    expect(problemSentence(locked)).toBe('Ana Ruiz is working on it: ask for a handoff instead.');
    expect(isKnownProblem(locked)).toBe(true);
    expect(problemSentence(problem('work-in-progress'))).toBe('Someone is working on it: ask for a handoff instead.');
  });

  it('takes the retry time of a rate limit from the problem', () => {
    expect(problemSentence(problem('rate-limited', {status: 429, retry_after: 35}))).toBe('Too many requests. Try again in 35 seconds.');
  });

  it('falls back to a sentence with the type for problems it has no copy for', () => {
    const unknown = problem('import-chain-broken');
    expect(problemSentence(unknown)).toBe('baton could not do this (import-chain-broken). Try again; if it keeps failing, copy the details for your admin.');
    expect(isKnownProblem(unknown)).toBe(false);
    expect(isKnownProblem(problem('self-approval'))).toBe(true);
  });

  it('reads a server’s unexpected error, which arrives as unavailable with status 500, as a problem with no sentence of its own', () => {
    const internal = problem('unavailable', {status: 500, title: 'Internal error'});
    expect(problemSentence(internal)).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    expect(isKnownProblem(internal)).toBe(false);
    expect(problemSentence(problem('unavailable', {status: 503}))).toBe('baton is read-only right now. Your change was not saved; try again in a moment.');
    expect(isKnownProblem(problem('unavailable', {status: 503}))).toBe(true);
  });

  it('copies details with the type, status, time and request id, nothing else', () => {
    const details = problemDetails(problem('import-chain-broken', {detail: 'secret body'}), new Date('2026-12-21T09:42:00Z'), 'req_1');
    expect(details).toBe('type: import-chain-broken\nstatus: 409\ntime: 2026-12-21T09:42:00.000Z\nrequest: req_1');
  });
});
