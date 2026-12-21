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

  it('takes the retry time of a rate limit from the problem', () => {
    expect(problemSentence(problem('rate-limited', {status: 429, retry_after: 35}))).toBe('Too many requests. Try again in 35 seconds.');
  });

  it('falls back to a sentence with the type for problems it has no copy for', () => {
    const unknown = problem('import-chain-broken');
    expect(problemSentence(unknown)).toBe('baton could not do this (import-chain-broken). Try again; if it keeps failing, copy the details for your admin.');
    expect(isKnownProblem(unknown)).toBe(false);
    expect(isKnownProblem(problem('self-approval'))).toBe(true);
  });

  it('copies details with the type, status, time and request id, nothing else', () => {
    const details = problemDetails(problem('import-chain-broken', {detail: 'secret body'}), new Date('2026-12-21T09:42:00Z'), 'req_1');
    expect(details).toBe('type: import-chain-broken\nstatus: 409\ntime: 2026-12-21T09:42:00.000Z\nrequest: req_1');
  });
});
