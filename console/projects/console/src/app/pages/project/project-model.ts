import type {Note, NoteSection} from 'baton-ui';

/** The note's sections in reading order, with their headings and their anchors (`#current-state`). */
export const NOTE_SECTIONS: readonly {readonly key: NoteSection['section']; readonly heading: string; readonly anchor: string; readonly empty: string}[] = [
  {key: 'purpose', heading: 'Purpose', anchor: 'purpose', empty: 'No purpose written yet.'},
  {key: 'current_state', heading: 'Current state', anchor: 'current-state', empty: 'No current state written yet.'},
  {key: 'decisions_gotchas', heading: 'Decisions and gotchas', anchor: 'decisions-and-gotchas', empty: 'No decisions or gotchas written yet.'},
  {key: 'links', heading: 'Links', anchor: 'links', empty: 'No links written yet.'},
];

/** The sections of a note in reading order, with each missing section present and empty. */
export function noteSections(note: Note | null): {readonly meta: (typeof NOTE_SECTIONS)[number]; readonly section: NoteSection | null}[] {
  return NOTE_SECTIONS.map((meta) => ({meta, section: note?.sections.find((section) => section.section === meta.key) ?? null}));
}

/** Whether a project has a note at all: a note with no written section is no note yet. */
export function hasNote(note: Note | null): boolean {
  return !!note && note.sections.some((section) => section.text.text.trim().length > 0);
}
