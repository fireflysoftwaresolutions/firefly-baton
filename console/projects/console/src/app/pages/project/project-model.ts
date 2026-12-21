import {absoluteTime, count, relativeTime, type Note, type NoteSection, type Project, type SourceBinding} from 'baton-ui';

/** The note's sections in reading order, with their headings and their anchors (`#current-state`). */
export const NOTE_SECTIONS: readonly {readonly key: NoteSection['section']; readonly heading: string; readonly anchor: string; readonly empty: string}[] = [
  {key: 'purpose', heading: 'Purpose', anchor: 'purpose', empty: 'No purpose written yet.'},
  {key: 'current_state', heading: 'Current state', anchor: 'current-state', empty: 'No current state written yet.'},
  {key: 'decisions_gotchas', heading: 'Decisions and gotchas', anchor: 'decisions-and-gotchas', empty: 'No decisions or gotchas written yet.'},
  {key: 'links', heading: 'Links', anchor: 'links', empty: 'No links written yet.'},
];

export const PRIORITY_LABELS: Record<Project['priority'], string> = {high: 'High priority', normal: 'Normal priority', low: 'Low priority'};

/** "Owned by the Payments team. Milestone Relay, due Jan 30 (in 40 days)." */
export function overviewAnswer(project: Project, now: Date, zone: string): string {
  const owner = `Owned by the ${project.team.name} team.`;
  if (!project.milestone && !project.due_date) return owner;
  const due = project.due_date ? new Date(`${project.due_date}T12:00:00Z`) : null;
  const dueText = due ? `due ${absoluteTime(due, now, zone).replace(/, \d\d:\d\d$/, '')} (${relativeTime(due, now)})` : null;
  if (project.milestone && dueText) return `${owner} Milestone ${project.milestone}, ${dueText}.`;
  if (project.milestone) return `${owner} Milestone ${project.milestone}.`;
  return `${owner} Due ${dueText!.replace(/^due /, '')}.`;
}

/** "6 sessions live now · 7 claims · 1 handoff waiting", from the records. */
export function liveLine(generated: Note['generated'] | undefined, handoffsWaiting: number | null): string | null {
  if (!generated) return null;
  const parts = [`${count(generated.live_sessions, 'session')} live now`, count(generated.active_claims, 'claim')];
  if (handoffsWaiting !== null) parts.push(`${count(handoffsWaiting, 'handoff')} waiting`);
  return parts.join(' · ');
}

/** The sections of a note in reading order, with each missing section present and empty. */
export function noteSections(note: Note | null): {readonly meta: (typeof NOTE_SECTIONS)[number]; readonly section: NoteSection | null}[] {
  return NOTE_SECTIONS.map((meta) => ({meta, section: note?.sections.find((section) => section.section === meta.key) ?? null}));
}

/** Whether a project has a note at all: a note with no written section is no note yet. */
export function hasNote(note: Note | null): boolean {
  return !!note && note.sections.some((section) => section.text.text.trim().length > 0);
}

/** "github.com/acme/payments (whole repository)", "Pricing share (all of it)", "github.com/acme/payments-docs (payments/)". */
export function sourceLine(binding: SourceBinding): string {
  const whole = binding.source.kind === 'git' ? 'whole repository' : 'all of it';
  return `${binding.source.display_url} (${binding.path_prefix ? binding.path_prefix : whole})`;
}

/** "Generated from records: default branch main · 2 branches with work · 9 open items · latest commit c3d4e5f". */
export function generatedLine(project: Project, generated: Note['generated'] | undefined): string | null {
  if (!generated) return null;
  const parts: string[] = [];
  if (project.default_branch) parts.push(`default branch ${project.default_branch}`);
  if (generated.branches?.length) parts.push(`${count(generated.branches.length, 'branch', 'branches')} with work`);
  parts.push(count(generated.open_items, 'open item'));
  if (generated.latest_commits?.length) parts.push(`latest commit ${generated.latest_commits[0]}`);
  return `Generated from records: ${parts.join(' · ')}`;
}
