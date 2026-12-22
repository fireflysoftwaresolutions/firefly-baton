import type {Note} from 'baton-ui';
import {hasNote, noteSections} from './project-model';

const generated = {open_items: 9, now_items: 4, live_sessions: 6, active_claims: 7, branches: [], latest_commits: []};

describe('project model', () => {
  it('lists every section in reading order, the missing ones empty', () => {
    const note: Note = {project: 'prj_payments', generated, sections: [{section: 'current_state', text: {text: 'Refunds split landed', author: null}, version: 12, updated_at: '2026-12-21T08:40:00Z'}]};
    expect(noteSections(note).map((entry) => [entry.meta.heading, entry.section?.version ?? null])).toEqual([
      ['Purpose', null],
      ['Current state', 12],
      ['Decisions and gotchas', null],
      ['Links', null],
    ]);
    expect(hasNote(note)).toBe(true);
    expect(hasNote({...note, sections: [{...note.sections[0], text: {text: '  ', author: null}}]})).toBe(false);
    expect(hasNote(null)).toBe(false);
  });
});
