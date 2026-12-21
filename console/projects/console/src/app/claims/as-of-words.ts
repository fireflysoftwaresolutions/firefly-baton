import {absoluteTime, problemSlug} from 'baton-ui';
import type {ApiError} from '../core/api';

/**
 * Why baton refused to show a past moment (R51): it has not happened yet, it is older than what baton keeps, or the
 * record did not exist then. Null for other failures.
 */
export function asOfRefusal(failure: ApiError | null, moment: string | null, what: string, now: Date, zone: string): string | null {
  if (!failure?.problem || !moment) return null;
  const problem = failure.problem;
  const slug = problemSlug(problem);
  if (slug === 'as-of-in-future') return `${moment} has not happened yet. Go back to now to see ${what}.`;
  if (slug === 'as-of-before-retention') {
    const oldest = problem.oldest_as_of ? absoluteTime(new Date(problem.oldest_as_of), now, zone) : null;
    return oldest ? `baton keeps history back to ${oldest}, and ${moment} is older. Choose a later moment.` : `${moment} is older than the history baton keeps. Choose a later moment.`;
  }
  if (failure.status === 404 && problem.did_not_exist_as_of) {
    if (!problem.existed_from) return `This record does not exist as of ${moment}, or you cannot see it.`;
    return `${what} did not exist as of ${moment}. It was created ${onDayAt(new Date(problem.existed_from), now, zone)}.`;
  }
  return null;
}

/** "today at 09:12", "on Dec 16 at 09:12", "on Dec 19, 2025". */
function onDayAt(date: Date, now: Date, zone: string): string {
  const written = absoluteTime(date, now, zone);
  const [day, time] = written.split(', ');
  if (time === undefined) return `today at ${written}`;
  return /^\d{4}$/.test(time) ? `on ${written}` : `on ${day} at ${time}`;
}
