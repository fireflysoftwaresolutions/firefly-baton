import {count, listOf, possessive, type Lesson, type LessonAnchors} from 'baton-ui';

/** A piece of a sentence; `code` pieces are paths, commands and errors, shown in monospace. */
export interface Segment {
  readonly text: string;
  readonly code?: boolean;
}

/** The plain text of a sentence made of segments, for toasts and labels. */
export function plain(segments: readonly Segment[]): string {
  return segments.map((segment) => segment.text).join('');
}

/** "a, b and c" with each value as code. */
function codeList(values: readonly string[]): Segment[] {
  const segments: Segment[] = [];
  values.forEach((value, index) => {
    if (index) segments.push({text: index === values.length - 1 ? ' and ' : ', '});
    segments.push({text: value, code: true});
  });
  return segments;
}

/** The parts of a lesson's anchors, as verbs of an agent: "touches src/api/**", "runs pytest". */
function anchorPhrases(anchors: LessonAnchors, form: 'touches' | 'touch'): Segment[][] {
  const third = form === 'touches';
  const phrases: Segment[][] = [];
  if (anchors.files?.length) phrases.push([{text: third ? 'touches ' : 'touch '}, ...codeList(anchors.files)]);
  if (anchors.commands?.length) phrases.push([{text: third ? 'runs ' : 'run '}, ...codeList(anchors.commands)]);
  if (anchors.errors?.length) phrases.push([{text: third ? 'hits ' : 'hit '}, ...codeList(anchors.errors)]);
  if (anchors.activities?.length) phrases.push([{text: `${third ? 'works' : 'work'} on ${listOf(anchors.activities)}`}]);
  if (anchors.stack?.length) phrases.push([{text: `${third ? 'uses' : 'use'} ${listOf(anchors.stack)}`}]);
  return phrases;
}

/** "touch src/api/** or run pytest" from phrases. */
function joined(phrases: readonly Segment[][]): Segment[] {
  return phrases.flatMap((phrase, index) => (index ? [{text: ' or '}, ...phrase] : phrase));
}

/** " when they touch src/api/** or run pytest", or nothing without anchors. */
function whenThey(anchors: LessonAnchors): Segment[] {
  const phrases = anchorPhrases(anchors, 'touch');
  return phrases.length ? [{text: ' when they '}, ...joined(phrases)] : [];
}

/** "When an agent touches src/api/** or runs pytest", or "Whenever an agent starts work" without anchors. */
export function anchorSegments(anchors: LessonAnchors): Segment[] {
  const phrases = anchorPhrases(anchors, 'touches');
  return phrases.length ? [{text: 'When an agent '}, ...joined(phrases)] : [{text: 'Whenever an agent starts work'}];
}

export function anchorWords(anchors: LessonAnchors): string {
  return plain(anchorSegments(anchors));
}

/** The reader's calendar date of a moment: "2026-12-21". */
export function dateIn(at: Date, zone: string): string {
  return new Intl.DateTimeFormat('en-CA', {year: 'numeric', month: '2-digit', day: '2-digit', timeZone: zone}).format(at);
}

/**
 * A calendar date ("2026-12-20", as lessons carry first_seen) in words: "today", "Dec 20", or "Dec 20, 2025" in
 * another year. Dates have no time zone, so they are never shifted into the reader's.
 */
export function calendarDay(date: string, now: Date, zone: string): string {
  const today = dateIn(now, zone);
  if (date === today) return 'today';
  const [year, month, day] = date.split('-').map(Number);
  const utc = new Date(Date.UTC(year, month - 1, day));
  const sameYear = date.slice(0, 4) === today.slice(0, 4);
  return new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', ...(sameYear ? {} : {year: 'numeric'}), timeZone: 'UTC'}).format(utc);
}

/** Whether a lesson came from the devkit import. */
export function isImported(lesson: Lesson): boolean {
  return lesson.imported === true || lesson.recorded_trust === 'imported';
}

/** The sentence before Confirm lesson: what confirming does for the project, and who gets it today. */
export function consequenceSegments(lesson: Lesson, project: string, author: string | null, placeholder: boolean): Segment[] {
  const when = whenThey(lesson.anchors);
  if (placeholder) {
    return [{text: `Its author is a placeholder from the devkit import, so it reaches no one yet. Once confirmed, the agents of everyone in ${project} get it`}, ...when, {text: '.'}];
  }
  return [
    {text: `Once confirmed, the agents of everyone in ${project} get this lesson`},
    ...when,
    {text: '.'},
    ...(author ? [{text: ` Until then only ${possessive(author)} agents get it.`}] : []),
  ];
}

export function consequence(lesson: Lesson, project: string, author: string | null, placeholder: boolean): string {
  return plain(consequenceSegments(lesson, project, author, placeholder));
}

/** The toast after confirming one lesson. */
export function confirmedToast(lesson: Lesson, project: string): string {
  return plain([{text: `Confirmed. The agents of everyone in ${project} get it`}, ...whenThey(lesson.anchors), {text: '.'}]);
}

export interface LessonCounts {
  readonly total: number;
  readonly imported: number;
  /** The author of every imported lesson, when one placeholder holds them all: "ana@old-mac". */
  readonly importedFor: string | null;
}

/**
 * The answer: "2,403 lessons in Payments wait for confirmation. The 3 that agents wrote reach only their
 * authors' agents; the 2,400 imported for ana@old-mac, a placeholder, reach no one yet."
 */
export function lessonsAnswer(counts: LessonCounts, project: string): string {
  if (!counts.total) return `No lessons wait for confirmation in ${project}.`;
  const head = `${count(counts.total, 'lesson')} in ${project} ${counts.total === 1 ? 'waits' : 'wait'} for confirmation.`;
  const agents = counts.total - counts.imported;
  const agentPart = agents ? `The ${agents.toLocaleString('en-US')} that agents wrote ${agents === 1 ? 'reaches' : 'reach'} only ${agents === 1 ? 'its author’s' : 'their authors’'} agents` : '';
  const importPart = counts.imported
    ? counts.importedFor
      ? `the ${counts.imported.toLocaleString('en-US')} imported for ${counts.importedFor}, a placeholder, ${counts.imported === 1 ? 'reaches' : 'reach'} no one yet`
      : `the ${counts.imported.toLocaleString('en-US')} imported ${counts.imported === 1 ? 'reaches' : 'reach'} only ${counts.imported === 1 ? 'its author’s' : 'their authors’'} agents`
    : '';
  const tail = [agentPart, importPart].filter(Boolean).join('; ');
  return tail ? `${head} ${tail.charAt(0).toUpperCase()}${tail.slice(1)}.` : head;
}
