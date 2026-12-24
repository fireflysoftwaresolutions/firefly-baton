import {chatAgentName, chipFor, count, listOf, type ChipState, type IconName, type Project, type WorkUnit, type WorkUnitCounts} from 'baton-ui';
import {projectOrder} from '../../core/projects';
import {kindOf, shortDate} from '../work/work-model';

/** One row of My work (console.md, My work, The rows): an item or a step, in the same four columns. */
export interface MyWorkRow {
  readonly unit: WorkUnit;
  /** The item type's icon in the kind tile, or the step's number in the same tile. */
  readonly tile: {readonly icon: IconName | null; readonly number: number | null};
  /** The item's type, or the step's item ("Step of EU fee benchmarks") or its run's goal for a run with no item. */
  readonly caption: string | null;
  readonly chip: ChipState | null;
  /** Under the chip of a pending step: "Waits for 7 Write the report", or "Ready to start" (D482). */
  readonly under: string | null;
  readonly who: {readonly words: string; readonly mark: 'person' | 'agent' | 'team' | null; readonly person: string; readonly agent: string | null};
  /** "Jan 9", "Overdue, due Dec 20" or "No date"; a step reads its item's (D473). */
  readonly due: {readonly text: string; readonly overdue: boolean; readonly none: boolean};
  /** An item's page, or the Run view at the step. */
  readonly link: {readonly commands: readonly string[]; readonly query: {readonly step: number} | null};
}

/** One card: a project, or null for the steps of runs in no project, which come last (D638). */
export interface MyWorkGroup {
  readonly project: Project | null;
  readonly rows: readonly MyWorkRow[];
}

export function myWorkRow(unit: WorkUnit): MyWorkRow {
  const step = unit.kind === 'step';
  const who = unit.responsible;
  const person = who?.member?.display_name ?? 'A former member';
  // A chat agent labelled only by its product is named by its app, "Claude in claude.ai" (D284).
  const agent = who?.agent ? chatAgentName(who.agent) : null;
  return {
    unit,
    tile: step ? {icon: null, number: unit.number ?? null} : {icon: kindOf(unit.item_type?.key ?? 'task').icon, number: null},
    caption: step ? stepCaption(unit) : (unit.item_type?.name ?? null),
    chip: step ? {group: 'steps', state: unit.state} : chipFor('item', unit.state),
    under: step && unit.state === 'pending' ? (unit.waits_for ? `Waits for ${unit.waits_for.number} ${unit.waits_for.name}` : 'Ready to start') : null,
    who: {
      // The person first on every agent (R46.5): "Lea Park · Claude Cowork".
      words: !who ? 'Nobody' : who.kind === 'team' ? `${who.team?.name ?? 'A'} team` : agent ? `${person} · ${agent}` : person,
      mark: !who ? null : who.kind === 'team' ? 'team' : agent ? 'agent' : 'person',
      person,
      agent,
    },
    due: unit.due_date ? {text: unit.overdue ? `Overdue, due ${shortDate(unit.due_date)}` : shortDate(unit.due_date), overdue: unit.overdue, none: false} : {text: 'No date', overdue: false, none: true},
    link: step && unit.run ? {commands: ['/runs', unit.run], query: unit.number ? {step: unit.number} : null} : {commands: ['/items', unit.id], query: null},
  };
}

function stepCaption(unit: WorkUnit): string | null {
  if (unit.item) return `Step of ${unit.item.title}`;
  if (unit.run_goal?.text) return `Step of the run ${unit.run_goal.text}`;
  return null;
}

/**
 * The reader's work in every project (console.md, My work): one card per project in the reader's project order, items
 * and steps in one list in the order listAssignments answers (due date, undated last; items before steps at one date;
 * the steps of one run by number), then a card for the steps of runs in no project. Work of a project the reader's
 * project list does not hold has no card.
 */
export function myWorkGroups(units: readonly WorkUnit[], projects: readonly Project[]): MyWorkGroup[] {
  const byId = new Map(projects.map((project) => [project.id, project]));
  const groups = new Map<string | null, MyWorkRow[]>();
  for (const unit of units) {
    const key = unit.project ?? null;
    if (key !== null && !byId.has(key)) continue;
    groups.set(key, [...(groups.get(key) ?? []), myWorkRow(unit)]);
  }
  const inProjects = [...groups.entries()]
    .filter(([key]) => key !== null)
    .map(([key, rows]) => ({project: byId.get(key!)!, rows}))
    .sort((a, b) => projectOrder(a.project, b.project));
  const loose = groups.get(null);
  return loose ? [...inProjects, {project: null, rows: loose}] : inProjects;
}

/**
 * The context line (D481, R57.16): the total first, then items and steps apart, counting what the list shows; the one
 * agent of the reader's that holds a row by name, two or more by number.
 * "4 open for you and Claude Cowork: 3 items and 1 step in 2 projects".
 */
export function myWorkContext(groups: readonly MyWorkGroup[]): string {
  const rows = groups.flatMap((group) => group.rows);
  if (!rows.length) return 'Nothing is on you or your agents';
  const items = rows.filter((row) => row.unit.kind === 'item').length;
  const steps = rows.length - items;
  const agents = new Map(rows.filter((row) => row.unit.responsible?.agent).map((row) => [row.unit.responsible!.agent!.id, row.who.agent!]));
  const whom = agents.size === 0 ? 'for you' : agents.size === 1 ? `for you and ${[...agents.values()][0]}` : `for you and your ${agents.size} agents`;
  const where = places(groups);
  if (!items || !steps) return `${count(rows.length, items ? 'open item' : 'open step')} ${whom} ${where}`;
  return `${rows.length} open ${whom}: ${count(items, 'item')} and ${count(steps, 'step')} ${where}`;
}

function places(groups: readonly MyWorkGroup[]): string {
  const named = groups.filter((group) => group.project).map((group) => group.project!);
  const outside = groups.some((group) => !group.project);
  if (!named.length) return 'outside any project';
  const inside = named.length === 1 ? `in ${named[0].name}` : `in ${count(named.length, 'project')}`;
  return outside ? `${inside} and outside any project` : inside;
}

/**
 * The team line (D472, AC-417): the open work given to the reader's teams that nobody has taken, which the list never
 * shows; null when none waits. "2 items given to the Payments team wait for one of you to take them."
 */
export function teamWorkLine(counts: Pick<WorkUnitCounts, 'team_items' | 'team_steps'>, teams: readonly string[]): string | null {
  const total = counts.team_items + counts.team_steps;
  if (!total) return null;
  const what = listOf([counts.team_items ? count(counts.team_items, 'item') : '', counts.team_steps ? count(counts.team_steps, 'step') : ''].filter(Boolean));
  const team = teams.length === 1 ? `the ${teams[0]} team` : teams.length > 1 ? `your ${teams.length} teams` : 'your teams';
  return total === 1 ? `${what} given to ${team} waits for one of you to take it.` : `${what} given to ${team} wait for one of you to take them.`;
}

/**
 * What a new read changed, for the one polite status (console.md, My work, Live): "My work changed: 1 step added.",
 * "1 step left your work."; null when the same work is listed.
 */
export function myWorkChange(before: readonly WorkUnit[], after: readonly WorkUnit[]): string | null {
  const was = new Set(before.map((unit) => unit.unit));
  const is = new Set(after.map((unit) => unit.unit));
  const added = after.filter((unit) => !was.has(unit.unit));
  const left = before.filter((unit) => !is.has(unit.unit));
  const words = (units: readonly WorkUnit[]) => {
    const items = units.filter((unit) => unit.kind === 'item').length;
    const steps = units.length - items;
    return listOf([items ? count(items, 'item') : '', steps ? count(steps, 'step') : ''].filter(Boolean));
  };
  const parts = [added.length ? `My work changed: ${words(added)} added.` : '', left.length ? `${words(left)} left your work.` : ''].filter(Boolean);
  return parts.length ? parts.join(' ') : null;
}
