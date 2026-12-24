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

/** Documents, spreadsheets, decks and data files: work people name by their file name, not code. */
const DOCUMENT = /\.(docx?|odt|rtf|pages|xlsx?|ods|csv|tsv|numbers|parquet|pptx?|odp|key|pdf)$/i;

/** A file anchor that names one document or data file, with no wildcard: it reads as its name ("EU fee report.docx"). */
function documentOf(pattern: string): string | null {
  if (/[*]/.test(pattern) || !DOCUMENT.test(pattern)) return null;
  return pattern.split('/').filter(Boolean).pop() ?? null;
}

/** The parts of a lesson's anchors, as verbs of an agent: "works on EU fee report.docx", "touches src/api/**", "runs pytest". */
function anchorPhrases(anchors: LessonAnchors, form: 'touches' | 'touch'): Segment[][] {
  const third = form === 'touches';
  const phrases: Segment[][] = [];
  const files = anchors.files ?? [];
  const documents = files.map(documentOf).filter((name): name is string => !!name);
  const paths = files.filter((pattern) => !documentOf(pattern));
  // A document reads in words, the way its team names it; a path stays code.
  if (documents.length) phrases.push([{text: third ? 'works on ' : 'work on '}, {text: listOf(documents)}]);
  if (paths.length) phrases.push([{text: third ? 'touches ' : 'touch '}, ...codeList(paths)]);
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
 * The context line, under 90 characters: "2,403 lessons wait for confirmation; 2,400 came from the import". Who each
 * lesson reaches is on its row, and what the import's placeholder holds back is the import line above the list.
 */
export function lessonsAnswer(counts: LessonCounts, project: string): string {
  if (!counts.total) return `No lessons wait for confirmation in ${project}.`;
  const head = `${count(counts.total, 'lesson')} ${counts.total === 1 ? 'waits' : 'wait'} for confirmation`;
  if (!counts.imported) return head;
  if (counts.imported === counts.total) return `${head}, all from the import`;
  return `${head}; ${counts.imported.toLocaleString('en-US')} came from the import`;
}

/** "2,400 lessons imported for ana@old-mac reach no one until the placeholder is merged.", while a placeholder holds them. */
export function importLine(counts: LessonCounts): string | null {
  if (!counts.imported || !counts.importedFor) return null;
  return `${count(counts.imported, 'lesson')} imported for ${counts.importedFor} ${counts.imported === 1 ? 'reaches' : 'reach'} no one until the placeholder is merged.`;
}
