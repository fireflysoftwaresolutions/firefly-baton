import type {Problem} from 'baton-ui';
import {ApiError} from '../core/api';
import {asOfRefusal} from './as-of-words';

const refusal = (status: number, slug: string, extra: Record<string, string> = {}) =>
  new ApiError(status, {type: `https://baton.firefly.dev/problems/${slug}`, title: slug, status, ...extra} as Problem, null);
const now = new Date('2026-12-21T09:42:05Z');

describe('asOfRefusal', () => {
  it('says a moment has not happened yet, is older than the history kept, or the record did not exist then', () => {
    expect(asOfRefusal(refusal(422, 'as-of-in-future'), 'Dec 22, 09:00', 'the claims map', now, 'Europe/Madrid')).toBe('Dec 22, 09:00 has not happened yet. Go back to now to see the claims map.');
    expect(asOfRefusal(refusal(422, 'as-of-before-retention', {oldest_as_of: '2025-11-21T00:00:00Z'}), 'Oct 1, 2025', 'the trace', now, 'Europe/Madrid')).toBe(
      'baton keeps history back to Nov 21, 2025, and Oct 1, 2025 is older. Choose a later moment.',
    );
  });

  it('says when a record that did not exist then was created, or that the reader may not see it', () => {
    const missing = (extra: Record<string, string>) => refusal(404, 'not-found', {did_not_exist_as_of: '2026-12-20T16:00:00Z', ...extra});
    expect(asOfRefusal(missing({existed_from: '2026-12-16T08:12:00Z'}), 'Dec 15, 17:00', 'c3d4e5f', now, 'Europe/Madrid')).toBe(
      'c3d4e5f did not exist as of Dec 15, 17:00. It was created on Dec 16 at 09:12.',
    );
    expect(asOfRefusal(missing({existed_from: '2026-12-21T08:12:00Z'}), 'Dec 20, 17:00', 'c3d4e5f', now, 'Europe/Madrid')).toBe(
      'c3d4e5f did not exist as of Dec 20, 17:00. It was created today at 09:12.',
    );
    expect(asOfRefusal(missing({}), 'Dec 20, 17:00', 'c3d4e5f', now, 'Europe/Madrid')).toBe('This record does not exist as of Dec 20, 17:00, or you cannot see it.');
  });

  it('leaves every other failure, and the present, to the page', () => {
    expect(asOfRefusal(refusal(404, 'not-found'), 'Dec 20, 17:00', 'x', now, 'Europe/Madrid')).toBeNull();
    expect(asOfRefusal(refusal(422, 'as-of-in-future'), null, 'x', now, 'Europe/Madrid')).toBeNull();
    expect(asOfRefusal(null, 'Dec 20, 17:00', 'x', now, 'Europe/Madrid')).toBeNull();
  });
});
