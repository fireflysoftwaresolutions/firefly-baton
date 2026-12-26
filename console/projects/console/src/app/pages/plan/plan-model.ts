import {count, isDirect, listOf, type AssigneeRef, type AssigneeWrite, type ChangelogEntry, type DistributionPreview, type DistributionUnit, type Plan, type PickOption, type PlanRevision, type PlanWork, type WorkUnit} from 'baton-ui';
import {approvalReset} from '../plans/plans-model';
import {canDo} from '../teams/teams-model';
import {shortDate} from '../work/work-model';

/** What the reader is and may do on this plan: their id, their teams, who they may assign, what they asked to take. */
export interface Reader {
  readonly id: string | null;
  readonly teams: ReadonlySet<string>;
  /** Whether the reader may change any role of a unit: the plan's owner, its accountable, a maintainer or an admin (R54.4). */
  readonly mayAssign: (unit: WorkUnit) => boolean;
  /** Units the reader has an open take request for (`item:<id>`, `step:<id>`). */
  readonly asked: ReadonlySet<string>;
}

/** The reader's one action in a unit's Responsible cell (DESIGN.md, Who does what). */
export type ReaderAction = 'assign' | 'ask' | 'asked' | 'take' | 'handback';

/** Work nobody has started yet: the only work that changes hands without a handoff (R54.7). */
const NOT_STARTED = new Set(['backlog', 'ready', 'pending']);
const OPEN = new Set(['backlog', 'ready', 'in_progress', 'blocked', 'in_review', 'pending', 'running', 'unverified']);

export interface UnitRow {
  readonly unit: WorkUnit;
  /** The step's number in its run, for the tile; null for an item. */
  readonly step: number | null;
}

/** Every unit in the plan's order, each step under its item with its number from its run. */
export function unitRows(work: Pick<PlanWork, 'units'>, stepNumbers: ReadonlyMap<string, number>): UnitRow[] {
  return work.units.map((unit) => ({unit, step: unit.kind === 'step' ? (unit.number ?? stepNumbers.get(unit.id) ?? null) : null}));
}

/** Whose work it is: the person behind a person or an agent. */
const personOf = (who: AssigneeRef | null | undefined): string | null => (who && who.kind !== 'team' ? (who.member?.id ?? null) : null);

/**
 * Nobody's work: Assign… to who may assign it, Ask to take it to everyone else, You asked once asked. A team's work:
 * Take it to its members. The reader's own work: Hand back…. Work someone is doing offers nothing here; its More
 * menu says to ask for a handoff.
 */
export function readerAction(unit: WorkUnit, reader: Reader): ReaderAction | null {
  if (!NOT_STARTED.has(unit.state)) return null;
  const who = unit.responsible;
  if (!who) {
    if (reader.asked.has(unit.unit)) return 'asked';
    return reader.mayAssign(unit) ? 'assign' : 'ask';
  }
  if (who.kind === 'team') return who.team && reader.teams.has(who.team.id) ? 'take' : null;
  return reader.id && personOf(who) === reader.id ? 'handback' : null;
}

/** "Ana Ruiz · Claude", "Payments team", "Nobody". */
export function holderWords(who: AssigneeRef | null | undefined): string {
  if (!who) return 'Nobody';
  if (who.kind === 'team') return `${who.team?.name ?? 'A'} team`;
  const name = who.member?.display_name ?? 'A former member';
  return who.agent ? `${name} · ${who.agent.label ?? 'an agent'}` : name;
}

/** The picker key of a holder, so the current one shows checked. */
export function holderKey(who: AssigneeRef | null | undefined): string | null {
  if (!who) return null;
  if (who.kind === 'team') return who.team ? `team:${who.team.id}` : null;
  if (who.agent) return `agent:${who.agent.id}`;
  return who.member ? `person:${who.member.id}` : null;
}

/** What to send for a holder. */
export function holderWrite(who: AssigneeRef): AssigneeWrite {
  if (who.kind === 'team' && who.team) return {team: who.team.id};
  if (who.agent) return {agent: who.agent.id};
  return {member: who.member?.id ?? ''};
}

export interface PersonLoad {
  readonly id: string;
  readonly name: string;
  /** "4 of 5": open items and steps of what they take on at once, never time. */
  readonly load: string;
  readonly over: boolean;
  /** "Away until Jan 6", shown in warning ink instead of the load. */
  readonly away: string | null;
}

/** People on this plan in name order, never by load (R59.6). */
export function peopleOnPlan(work: Pick<PlanWork, 'units' | 'totals'>): PersonLoad[] {
  const away = new Map<string, string>();
  for (const unit of work.units) {
    const until = unit.responsible?.away_until;
    const id = personOf(unit.responsible);
    if (id && until) away.set(id, until);
  }
  return [...work.totals.load]
    .sort((a, b) => a.person.display_name.localeCompare(b.person.display_name))
    .map(({person, load}) => ({
      id: person.id,
      name: person.display_name,
      load: `${load.open} of ${load.capacity}`,
      over: load.open > load.capacity,
      away: away.has(person.id) ? `Away until ${shortDate(away.get(person.id)!)}` : null,
    }));
}

/** Open units with nobody on them. */
export function nobodyCount(work: Pick<PlanWork, 'units'>): number {
  return work.units.filter((unit) => !unit.responsible && OPEN.has(unit.state)).length;
}

/** "9 items and 5 steps; 4 with nobody on them". */
export function unitsMeta(work: Pick<PlanWork, 'units'>): string {
  // The list shows every unit, done ones too, so the count is of what it shows.
  const items = work.units.filter((unit) => unit.kind === 'item').length;
  const steps = work.units.length - items;
  const nobody = nobodyCount(work);
  const parts = `${count(items, 'item')} and ${count(steps, 'step')}`;
  return nobody ? `${parts}; ${nobody} with nobody on them` : `${parts}; everyone has their part`;
}

/**
 * The page's context line: who owns the plan and its approval for the owner, who decides for everyone else. A draft
 * whose approval a revision reset is a draft again after the version that approval covered, read from its revisions
 * as the plan tab reads it: the server clears the approved version on that reset (approvalReset).
 */
export function planContext(
  plan: Pick<Plan, 'kind' | 'owner' | 'state' | 'approved_version' | 'version' | 'settings' | 'superseded_by'>,
  readerId: string | null,
  supersededTitle: string | null,
  revisions: readonly Pick<PlanRevision, 'version' | 'approval_reset_from'>[] = [],
): string {
  if (plan.state === 'superseded') return `Superseded by ${supersededTitle ?? plan.superseded_by ?? 'a newer plan'}`;
  const owner = plan.owner?.display_name ?? 'Nobody';
  if (!plan.owner || plan.owner.id !== readerId) return plan.owner ? `${owner} owns it and decides who does what` : 'Nobody owns it yet';
  const reset = approvalReset(plan, revisions);
  const state = plan.state === 'approved' ? `approved at version ${plan.approved_version ?? plan.version}` : reset ? `a draft again after version ${reset.approval_reset_from}` : 'a draft';
  const milestone = plan.settings?.milestone;
  const target = milestone ? `, for ${milestone.name}${milestone.due_date ? ` due ${shortDate(milestone.due_date)}` : ''}` : '';
  return `${owner} owns it, ${state}${target}`;
}

export interface DistributionSummary {
  /** What applying sends: each unit with the holder it gets. */
  readonly changes: {readonly unit: string; readonly responsible: AssigneeWrite}[];
  /** "Apply to 3 units", or null when nothing would change. */
  readonly apply: string | null;
  /** The people the change reaches, by name. */
  readonly told: string[];
  readonly reasonLabel: string;
  /** "11 units stay as they are", with one line per reason. */
  readonly leftAlone: {readonly heading: string; readonly lines: string[]} | null;
}

/** What a distribution changes, with the reader's overrides (R55.2): the counts and words of the dialog. */
export function distributionSummary(preview: Pick<DistributionPreview, 'units'>, overrides: ReadonlyMap<string, PickOption>): DistributionSummary {
  const changes: {unit: string; responsible: AssigneeWrite}[] = [];
  const told = new Set<string>();
  for (const one of preview.units.filter((unit) => unit.offered)) {
    const override = overrides.get(one.unit.unit);
    if (override) {
      if (override.key === holderKey(one.current)) continue;
      changes.push({unit: one.unit.unit, responsible: override.write});
      told.add(override.group === 'agent' ? (override.person ?? override.name) : override.name);
    } else if (one.proposed && holderKey(one.proposed) !== holderKey(one.current)) {
      changes.push({unit: one.unit.unit, responsible: holderWrite(one.proposed)});
      if (one.proposed.kind === 'team') told.add(holderWords(one.proposed));
      else if (one.proposed.member) told.add(one.proposed.member.display_name);
    }
  }
  const alone = preview.units.filter((unit) => !unit.offered);
  const byWhy = new Map<string, string[]>();
  for (const one of alone) byWhy.set(one.why, [...(byWhy.get(one.why) ?? []), one.unit.title]);
  const names = [...told].sort((a, b) => a.localeCompare(b));
  return {
    changes,
    apply: changes.length ? `Apply to ${count(changes.length, 'unit')}` : null,
    told: names,
    reasonLabel: `Why, shown to the ${count(names.length, 'person', 'people')} it changes`,
    leftAlone: alone.length
      ? {heading: `${count(alone.length, 'unit')} stay${alone.length === 1 ? 's' : ''} as they are`, lines: [...byWhy].map(([why, titles]) => `${listOf(titles)}: ${why}`)}
      : null,
  };
}

/** One change of who does what in words: "Lea Park gave Interview two DE acquirers to Ana Ruiz". */
export function changeSentence(entry: Pick<ChangelogEntry, 'type' | 'attribution' | 'change'>, title: string): string {
  const actor = entry.attribution.member?.display_name ?? 'Someone outside baton';
  const change = entry.change ?? {};
  const to = change.assignee_to ? holderWords(change.assignee_to) : null;
  switch (change.via) {
    case 'hand_back':
      return `${actor} handed back ${title}`;
    case 'take':
    case 'team_take':
      return `${actor} took ${title}`;
    case 'handoff':
      return to ? `${actor} handed ${title} over to ${to}` : `${actor} handed ${title} over`;
    case 'distribution':
      return to ? `${actor} gave ${title} to ${to} in a distribution` : `${actor} distributed ${title}`;
    default:
      return to ? `${actor} gave ${title} to ${to}` : `${actor} changed who does ${title}`;
  }
}

/** What the picker needs beyond the candidates: what each can do, and the project's team. */
export interface PickContext {
  /** The capabilities of a member or an agent, by id; empty when unknown. */
  readonly capabilities: (id: string) => readonly string[];
  readonly team: {readonly id: string; readonly name: string; readonly members: number} | null;
}

/** The picker's choices for a unit: who may take it (R55.3), the project's team, then the agents with their person. */
export function pickOptions(candidates: DistributionUnit['candidates'], context: PickContext): PickOption[] {
  const sub = (id: string, load: {open: number; capacity: number}) => {
    const can = context.capabilities(id);
    const room = `${load.open} of ${load.capacity} open`;
    return can.length ? `${canDo(can)}; ${room}` : room;
  };
  const people: PickOption[] = [];
  const agents: PickOption[] = [];
  for (const {holder, load} of candidates) {
    // The person herself in the console or a terminal (host_kind direct) is never offered as an agent (D726).
    if (holder.kind === 'team' || !holder.member || isDirect(holder.agent)) continue;
    if (holder.agent) {
      agents.push({key: `agent:${holder.agent.id}`, group: 'agent', name: holderWords(holder), person: holder.member.display_name, agent: holder.agent.label ?? 'Agent', sub: sub(holder.agent.id, load), write: {agent: holder.agent.id}});
    } else {
      people.push({
        key: `person:${holder.member.id}`,
        group: 'person',
        name: holder.member.display_name,
        sub: sub(holder.member.id, load),
        away: holder.away_until ? `Away until ${shortDate(holder.away_until)}` : null,
        write: {member: holder.member.id},
      });
    }
  }
  const byName = (a: PickOption, b: PickOption) => a.name.localeCompare(b.name);
  const team = context.team ? [{key: `team:${context.team.id}`, group: 'team' as const, name: `${context.team.name} team`, sub: `${count(context.team.members, 'member')}; the first to take it holds it`, write: {team: context.team.id}}] : [];
  return [...people.sort(byName), ...team, ...agents.sort(byName)];
}
