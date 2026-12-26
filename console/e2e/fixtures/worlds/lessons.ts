// The lessons area of the fixture world: lessons that reach only their authors until someone in the project confirms
// them. In EU fee launch, four by agents, on a document, a spreadsheet of data and a fact check before the one on code.
// In Payments, three by agents and 2,400 that came with the devkit import, by the placeholder ana@old-mac. Test data only.
import type {Lesson, LessonAnchors} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {members, placeholder, type Person} from '../world.ts';

const payments = 'prj_payments';

const launch = 'prj_eu_fee_launch';

const lesson = (id: string, title: string, anchors: LessonAnchors, extra: Partial<Lesson>, project = payments): Lesson => ({
  id,
  scope: {kind: 'project', project},
  title,
  kind: 'pitfall',
  severity: 'medium',
  status: 'open',
  occurrences: 1,
  anchors,
  first_seen: '2026-12-21',
  last_seen: '2026-12-21',
  shared: false,
  confirmed_by: null,
  confirmed_at: null,
  version: 1,
  ...extra,
});

const byAgent = (who: Person, firstSeen: string): Partial<Lesson> => ({
  recorded_by: members[who].id,
  recorded_trust: 'mcp_device',
  author_label: members[who].display_name,
  first_seen: firstSeen,
  last_seen: firstSeen,
});

/** The three lessons agents wrote, newest first as the server lists them. */
export function agentLessons(): Lesson[] {
  return [
    lesson('L-ana0uvlock01', 'Regenerate uv.lock after a rebase; never merge it by hand.', {files: ['uv.lock']}, byAgent('ana', '2026-12-21')),
    lesson(
      'L-ben0refund01',
      'Run the refund tests with the ledger fixture loaded: uv run pytest packages/server -k refunds. Without it they pass for the wrong reason.',
      {files: ['src/api/**'], commands: ['pytest']},
      byAgent('ben', '2026-12-20'),
    ),
    lesson(
      'L-cara0round01',
      'src/ledger/rounding.py rounds half to even, as the bank does. Change it only together with the bank client.',
      {files: ['src/ledger/**']},
      byAgent('cara', '2026-12-19'),
    ),
  ];
}

/**
 * The lessons agents wrote in EU fee launch, newest first as the server lists them: the report, the benchmark data
 * and the fact check come before the fee engine's code.
 */
export function launchLessons(): Lesson[] {
  return [
    lesson('L-ana0source01', 'Quote every fee with its source and the date of that source; the proposal cites both.', {files: ['pricing/EU fee report.docx']}, byAgent('ana', '2026-12-21'), launch),
    lesson('L-ben0rates01', 'Convert fees to euro at the ECB rate of the source’s date, never today’s rate.', {files: ['data/EU fee benchmarks.xlsx']}, byAgent('ben', '2026-12-21'), launch),
    lesson('L-lea0check01', 'Send a question about a country’s fees to its reviewer before the summary uses the answer.', {activities: ['fact check']}, byAgent('lea', '2026-12-21'), launch),
    lesson('L-ben0engine01', 'Load the 2026 rates before the fee engine tests: uv run pytest fee_engine.', {files: ['fee_engine/**'], commands: ['pytest']}, byAgent('ben', '2026-12-20'), launch),
  ];
}

/** Lessons the devkit import brought, each the way ana@old-mac wrote it on the old laptop. */
const IMPORTED: readonly [string, LessonAnchors][] = [
  ['Load the ledger fixture before the refund tests; without it they pass for the wrong reason.', {files: ['src/api/**'], commands: ['pytest']}],
  ['Regenerate the fee table snapshot after changing rounding; the test compares it byte for byte.', {files: ['src/billing/**']}],
  ['Run alembic upgrade head before the integration tests; the fixtures expect the latest schema.', {commands: ['alembic', 'pytest']}],
  ['Keep currency codes upper case in the ledger; the bank rejects lower case.', {files: ['src/ledger/**']}],
  ['Restart the worker after changing settings.toml; it reads the file once at start.', {files: ['settings.toml']}],
  ['Use the sandbox key for the payments client in tests; the live key blocks after three failures.', {files: ['tests/**'], errors: ['401 Unauthorized']}],
];

/** The id of the n-th imported lesson: "L-imp0000001k". */
export const importedId = (index: number) => `L-imp${index.toString(36).padStart(8, '0')}`;

export function importedLesson(index: number): Lesson {
  const [title, anchors] = IMPORTED[index % IMPORTED.length];
  const day = 1 + (index % 28);
  return lesson(importedId(index), title, anchors, {
    recorded_by: placeholder.id,
    recorded_trust: 'imported',
    imported: true,
    author_label: placeholder.display_name,
    occurrences: 1 + (index % 4),
    first_seen: `2026-${index % 2 ? '10' : '11'}-${String(day).padStart(2, '0')}`,
    last_seen: '2026-12-01',
  });
}

/** How many lessons came with the import, and how many more arrive while the reader confirms them all. */
export const IMPORTED_COUNT = 2400;
export const ARRIVING = 12;
