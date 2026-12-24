import type {BoardLane, GivePerson, GiveTeam, Member, MemberRef, ProjectGrant, Team} from 'baton-ui';
import {shortDate} from './work-model';

/** What Give to… is offered from: the same on the board and on a plan (console.md, one dialog for cards, items and steps). */
export interface GiveSources {
  /** The project's board lanes: a person's lane gives their open work, a team's lane its open cards. */
  readonly lanes: readonly BoardLane[];
  /** The project's own team. */
  readonly team: {readonly id: string; readonly name: string} | null;
  /** The organization's teams, with their members. */
  readonly teams: readonly Team[];
  /** The project's grants; viewers take no work. */
  readonly grants: readonly ProjectGrant[];
  /** The organization's members by id: who is active, their capacity and when they are away. */
  readonly members: ReadonlyMap<string, Member>;
  /** Who has the work now: always offered, so the dialog can say so. */
  readonly holder: MemberRef | null;
  readonly readerId: string | null;
}

/**
 * Who can take it: the project's people (its team's members and everyone with a role in it but viewers), the
 * person who has it now, and anyone with a lane on the board, whatever the board is grouped by; in name order. A
 * lane gives the person's open work; otherwise their profile's capacity with the open work baton does not show here.
 */
export function givePeople(sources: GiveSources): GivePerson[] {
  const people = new Map<string, GivePerson>();
  const add = (id: string, name: string) => {
    if (people.has(id)) return;
    const member = sources.members.get(id);
    if (member && member.status !== 'active') return;
    const away = member?.availability?.away ? (member.availability.until ?? null) : null;
    people.set(id, {id, name, open: 0, capacity: member?.capacity ?? 0, away: away ? shortDate(away) : null, you: id === sources.readerId});
  };
  for (const lane of sources.lanes) {
    const member = lane.kind === 'person' ? lane.holder?.member : null;
    if (!member) continue;
    people.set(member.id, {
      id: member.id,
      name: member.display_name,
      open: lane.load?.open ?? 0,
      capacity: lane.load?.capacity ?? 0,
      away: lane.holder?.away_until ? shortDate(lane.holder.away_until) : null,
      you: member.id === sources.readerId,
    });
  }
  for (const one of sources.teams.find((candidate) => candidate.id === sources.team?.id)?.members ?? []) add(one.member.id, one.member.display_name);
  for (const grant of sources.grants) if (grant.role !== 'viewer') add(grant.member.id, grant.member.display_name);
  if (sources.holder) add(sources.holder.id, sources.holder.display_name);
  return [...people.values()].sort((a, b) => a.name.localeCompare(b.name));
}

/** The project's teams: its own team and the teams with a lane on the board, with the open work in their lane. */
export function giveTeams(sources: GiveSources): GiveTeam[] {
  const lanes = sources.lanes.filter((lane) => lane.kind === 'team' && lane.holder?.team);
  const ids = new Map<string, string>(lanes.map((lane) => [lane.holder!.team!.id, lane.holder!.team!.name]));
  if (sources.team && !ids.has(sources.team.id)) ids.set(sources.team.id, sources.team.name);
  return [...ids].map(([id, name]) => {
    const lane = lanes.find((one) => one.holder!.team!.id === id);
    const size = sources.teams.find((team) => team.id === id)?.members?.length ?? 0;
    // Without the board's lanes, the dialog says the team's size only.
    const laneOpen = !sources.lanes.length ? null : lane ? lane.cells.reduce((sum, cell) => sum + cell.cards.filter((one) => one.state !== 'done' && one.state !== 'canceled').length, 0) : 0;
    return {id, name: /team$/i.test(name) ? name : `${name} team`, size, laneOpen};
  });
}
