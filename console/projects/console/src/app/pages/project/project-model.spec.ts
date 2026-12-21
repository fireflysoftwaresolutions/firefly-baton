import type {Note, Project} from 'baton-ui';
import {generatedLine, hasNote, liveLine, noteSections, overviewAnswer, sourceLine} from './project-model';

const now = new Date('2026-12-21T10:42:00+01:00');
const project = (extra: Partial<Project> = {}): Project => ({
  id: 'prj_payments',
  key: 'acme/payments',
  name: 'Payments',
  team: {id: 'team_payments', name: 'Payments'},
  visibility: 'organization',
  status: 'active',
  priority: 'high',
  tags: [],
  your_role: 'maintainer',
  version: 1,
  ...extra,
});
const generated = {open_items: 9, now_items: 4, live_sessions: 6, active_claims: 7, branches: ['feat/fees', 'feat/refunds'], latest_commits: ['c3d4e5f']};

describe('project model', () => {
  it('answers who owns the project and its milestone with the time left', () => {
    expect(overviewAnswer(project({milestone: 'Relay', due_date: '2027-01-30'}), now, 'Europe/Madrid')).toBe('Owned by the Payments team. Milestone Relay, due Jan 30 (in 40 days).');
    expect(overviewAnswer(project(), now, 'Europe/Madrid')).toBe('Owned by the Payments team.');
    expect(overviewAnswer(project({milestone: 'Relay'}), now, 'Europe/Madrid')).toBe('Owned by the Payments team. Milestone Relay.');
  });

  it('counts what lives now from the records', () => {
    expect(liveLine(generated, 1)).toBe('6 sessions live now · 7 claims · 1 handoff waiting');
    expect(liveLine({...generated, live_sessions: 1, active_claims: 0}, null)).toBe('1 session live now · 0 claims');
  });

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

  it('writes sources and the generated part in words', () => {
    expect(sourceLine({id: 'b', project: 'p', path_prefix: '', source: {id: 's', kind: 'git', normalized_url: 'x', display_url: 'github.com/acme/payments'}})).toBe('github.com/acme/payments (whole repository)');
    expect(sourceLine({id: 'f', project: 'p', path_prefix: '', source: {id: 's2', kind: 'folder', normalized_url: 'y', display_url: 'Pricing share'}})).toBe('Pricing share (all of it)');
    expect(generatedLine(project({default_branch: 'main'}), generated)).toBe('Generated from records: default branch main · 2 branches with work · 9 open items · latest commit c3d4e5f');
  });
});
