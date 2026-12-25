import type {FailureDetails} from './copy-details';
import {problemSentence, statusSentence, type ProblemContext} from './problems';

/**
 * A failure as a screen says it: the sentence, and baton's failure behind it, so the screen can offer Copy details
 * beside a sentence the console has no words of its own for. A check of the screen's own (a name too long, a
 * blocked pop-up) has no failure behind it.
 */
export interface Said {
  readonly text: string;
  readonly failure: FailureDetails | null;
}

/** A sentence a screen says, with baton's failure when its answer is behind the sentence. */
export function said(text: string, failure: FailureDetails | null = null): Said {
  return {text, failure};
}

/**
 * The sentence for an action that failed: the console's own for the problem baton answered with, or for what the
 * status means when the answer has no problem detail, or the screen's `fallback` when baton did not answer. It keeps
 * the failure, so Copy details can show beside the generic sentence.
 */
export function saidFor(failure: FailureDetails, fallback: string, context: ProblemContext = {}): Said {
  const text = failure.problem ? problemSentence(failure.problem, context) : (statusSentence(failure.status ?? 0, context) ?? fallback);
  return said(text, failure);
}

/** A failure line as a shared part takes it: a plain sentence has no failure behind it; an empty one shows nothing. */
export function asSaid(error: string | Said | null | undefined): Said | null {
  if (!error) return null;
  return typeof error === 'string' ? said(error) : error;
}
