import type {Problem} from '../api';
import type {FailureDetails} from './copy-details';
import {asSaid, saidFor} from './said';

const AT = new Date('2026-12-21T09:42:00Z');

const failed = (problem: Problem | null, requestId: string | null = 'req_7c2e91d04a5b'): FailureDetails => ({problem, requestId, at: AT});

describe('saidFor', () => {
  it('says the generic sentence for a problem the console has no words for, and keeps the failure for Copy details', () => {
    const failure = failed({type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500});
    const said = saidFor(failure, 'baton did not answer, so nothing changed. Try again in a moment.');
    expect(said.text).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    expect(said.failure).toBe(failure);
  });

  it('says the console’s own sentence for a problem it knows, named from the context', () => {
    const said = saidFor(failed({type: 'https://baton.firefly.dev/problems/forbidden', title: 'Forbidden', status: 403}), 'fallback', {project: 'Payments'});
    expect(said.text).toBe('You cannot do this in Payments. Ask a maintainer of Payments.');
  });

  it('says the screen’s own sentence when baton did not answer', () => {
    const failure = failed(null, null);
    const said = saidFor(failure, 'baton did not answer, so the name is unchanged. Try again in a moment.');
    expect(said.text).toBe('baton did not answer, so the name is unchanged. Try again in a moment.');
  });

  // An answer with no problem detail: an empty body, or a proxy's own page. Its status still says what happened.
  const answered = (status: number): FailureDetails => ({problem: null, requestId: null, at: AT, status});
  const fallback = 'baton did not answer, so nothing changed. Try again in a moment.';

  it('says a version refusal answered with no problem detail as one, and offers a reload for the current version', () => {
    const said = saidFor(answered(412), fallback);
    expect(said.text).toBe('Someone changed this while you were reading. Reload the page to see the current version.');
    expect(saidFor(answered(428), fallback).text).toBe('Someone changed this while you were reading. Reload the page to see the current version.');
  });

  it('says what each status with one meaning means when its answer has no problem detail, named from the context', () => {
    expect(saidFor(answered(401), fallback).text).toBe('Your session ended. Sign in again to continue.');
    expect(saidFor(answered(403), fallback, {project: 'Payments'}).text).toBe('You cannot do this in Payments. Ask a maintainer of Payments.');
    expect(saidFor(answered(404), fallback).text).toBe('This no longer exists, or you cannot see it.');
    expect(saidFor(answered(429), fallback).text).toBe('Too many requests. Try again in a moment.');
  });

  it('says an empty 403 on a page of the organization, with no project, as a refusal in the organization', () => {
    expect(saidFor(answered(403), fallback, {organization: 'Acme'}).text).toBe('You cannot do this in Acme. Ask an admin of Acme.');
    // A page of a project still names the project, even when it knows the organization too.
    expect(saidFor(answered(403), fallback, {project: 'Payments', organization: 'Acme'}).text).toBe('You cannot do this in Payments. Ask a maintainer of Payments.');
  });

  it('keeps the screen’s own sentence for a status with no one meaning, or no answer at all', () => {
    expect([0, 400, 409, 500, 502, 503, 504].map((status) => saidFor(answered(status), fallback).text)).toEqual(Array(7).fill(fallback));
  });
});

describe('asSaid', () => {
  it('reads a plain sentence as one with no failure behind it, and keeps a said one whole', () => {
    expect(asSaid('Write a name of 1 to 120 characters.')).toEqual({text: 'Write a name of 1 to 120 characters.', failure: null});
    const said = saidFor(failed({type: 'https://baton.firefly.dev/problems/unavailable', title: 'x', status: 500}), 'fallback');
    expect(asSaid(said)).toBe(said);
    expect(asSaid(null)).toBeNull();
    expect(asSaid('')).toBeNull();
  });
});
