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
