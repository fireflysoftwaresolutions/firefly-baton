import type {Lesson} from 'baton-ui';
import {anchorSegments, anchorWords, calendarDay, confirmedToast, consequence, importLine, isImported, lessonsAnswer} from './lessons-model';

const lesson = (extra: Partial<Lesson> = {}): Lesson => ({
  id: 'L-1',
  scope: {kind: 'project', project: 'prj_payments'},
  title: 'Run the refund tests with the ledger fixture loaded.',
  kind: 'pitfall',
  severity: 'medium',
  status: 'open',
  occurrences: 1,
  anchors: {files: ['src/api/**'], commands: ['pytest']},
  first_seen: '2026-12-20T15:12:00Z',
  last_seen: '2026-12-20T15:12:00Z',
  version: 1,
  ...extra,
});

describe('lessons model', () => {
  it('writes anchors in words', () => {
    expect(anchorWords({files: ['src/api/**'], commands: ['pytest']})).toBe('When an agent touches src/api/** or runs pytest');
    expect(anchorWords({files: ['uv.lock']})).toBe('When an agent touches uv.lock');
    expect(anchorWords({})).toBe('Whenever an agent starts work');
  });

  it('names a document or a data file in words, by its name, and keeps code paths as code', () => {
    expect(anchorSegments({files: ['pricing/EU fee report.docx']})).toEqual([{text: 'When an agent '}, {text: 'works on '}, {text: 'EU fee report.docx'}]);
    expect(anchorWords({files: ['data/EU fee benchmarks.xlsx', 'fee_engine/**'], commands: ['pytest']})).toBe('When an agent works on EU fee benchmarks.xlsx or touches fee_engine/** or runs pytest');
    expect(anchorSegments({files: ['reports/*.docx']})).toEqual([{text: 'When an agent '}, {text: 'touches '}, {text: 'reports/*.docx', code: true}]);
    expect(consequence(lesson({anchors: {files: ['pricing/EU fee report.docx'], activities: ['fact check']}}), 'EU fee launch', 'Ana Ruiz', false)).toBe(
      'Once confirmed, the agents of everyone in EU fee launch get this lesson when they work on EU fee report.docx or work on fact check. Until then only Ana Ruiz’s agents get it.',
    );
  });

  it('marks paths, commands and errors as code, and nothing else', () => {
    expect(anchorSegments({files: ['src/api/**', 'uv.lock'], errors: ['KeyError'], activities: ['backend']})).toEqual([
      {text: 'When an agent '},
      {text: 'touches '},
      {text: 'src/api/**', code: true},
      {text: ' and '},
      {text: 'uv.lock', code: true},
      {text: ' or '},
      {text: 'hits '},
      {text: 'KeyError', code: true},
      {text: ' or '},
      {text: 'works on backend'},
    ]);
  });

  it('says what confirming does, and who gets the lesson today', () => {
    expect(consequence(lesson(), 'Payments', 'Ben Okafor', false)).toBe(
      'Once confirmed, the agents of everyone in Payments get this lesson when they touch src/api/** or run pytest. Until then only Ben Okafor’s agents get it.',
    );
    expect(consequence(lesson(), 'Payments', null, true)).toBe(
      'Its author is a placeholder from the devkit import, so it reaches no one yet. Once confirmed, the agents of everyone in Payments get it when they touch src/api/** or run pytest.',
    );
    expect(confirmedToast(lesson(), 'Payments')).toBe('Confirmed. The agents of everyone in Payments get it when they touch src/api/** or run pytest.');
  });

  it('writes calendar dates without shifting them into the reader’s time zone', () => {
    const now = new Date('2026-12-21T09:42:05Z');
    expect(calendarDay('2026-12-21', now, 'Europe/Madrid')).toBe('today');
    expect(calendarDay('2026-12-20', now, 'Europe/Madrid')).toBe('Dec 20');
    expect(calendarDay('2026-12-20', now, 'America/Los_Angeles')).toBe('Dec 20');
    expect(calendarDay('2026-12-21', new Date('2026-12-21T02:00:00Z'), 'America/Los_Angeles')).toBe('Dec 21');
    expect(calendarDay('2025-11-03', now, 'Europe/Madrid')).toBe('Nov 3, 2025');
  });

  it('tells imported lessons apart', () => {
    expect(isImported(lesson({recorded_trust: 'imported'}))).toBe(true);
    expect(isImported(lesson({recorded_trust: 'mcp_device'}))).toBe(false);
  });

  it('answers in one short line how many wait and how many came from the import; who each reaches is on its row', () => {
    expect(lessonsAnswer({total: 2403, imported: 2400, importedFor: 'ana@old-mac'}, 'Payments')).toBe('2,403 lessons wait for confirmation; 2,400 came from the import');
    expect(lessonsAnswer({total: 2400, imported: 2400, importedFor: 'ana@old-mac'}, 'Payments')).toBe('2,400 lessons wait for confirmation, all from the import');
    expect(lessonsAnswer({total: 4, imported: 1, importedFor: null}, 'Payments')).toBe('4 lessons wait for confirmation; 1 came from the import');
    expect(lessonsAnswer({total: 1, imported: 0, importedFor: null}, 'Payments')).toBe('1 lesson waits for confirmation');
    expect(lessonsAnswer({total: 0, imported: 0, importedFor: null}, 'Payments')).toBe('No lessons wait for confirmation in Payments.');
  });

  it('says in one line what the import’s placeholder holds back, while one holds it', () => {
    expect(importLine({total: 2403, imported: 2400, importedFor: 'ana@old-mac'})).toBe('2,400 lessons imported for ana@old-mac reach no one until the placeholder is merged.');
    expect(importLine({total: 3, imported: 1, importedFor: 'ana@old-mac'})).toBe('1 lesson imported for ana@old-mac reaches no one until the placeholder is merged.');
    expect(importLine({total: 3, imported: 2, importedFor: null})).toBeNull();
    expect(importLine({total: 3, imported: 0, importedFor: 'ana@old-mac'})).toBeNull();
  });
});
