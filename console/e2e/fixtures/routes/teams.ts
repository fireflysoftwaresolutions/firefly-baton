// Teams of Acme for the team pages: one team, and its view with each person's role, capabilities, agents, load and
// availability (reportTeam). Loads count open work against capacity, never time.
import type {Team, TeamView} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule} from '../server.ts';
import {members, teams, type Person, type World} from '../world.ts';
import {AGENTS} from '../worlds/plan-work.ts';

const LOADS: Partial<Record<Person, [number, number]>> = {ana: [4, 5], ben: [3, 5], cara: [2, 4], lea: [4, 5], raj: [1, 5], tom: [0, 5]};
const personOf = (id: string) => (Object.keys(members) as Person[]).find((one) => members[one].id === id)!;

/**
 * A team's view (reportTeam): each member with only their agents that ran a session in the team's projects (R46.9,
 * D530), and an agent's live sessions there; so Payments lists Lea 2, Ana 3, Ben 2 and Tom none, and Ledger lists none
 * for Cara, whose Claude Code worked only in Payments' projects.
 */
function viewOf(team: Team, world: World): TeamView {
  const projects = new Set(world.projects.filter((project) => project.team?.id === team.id).map((project) => project.id));
  const here = world.sessions.filter((session) => session.project && projects.has(session.project.id));
  return {
    team: {id: team.id, name: team.name},
    rows: (team.members ?? []).map(({member, role}) => {
      const person = personOf(member.id);
      const [open, capacity] = LOADS[person] ?? [0, 5];
      return {
        member,
        role,
        capabilities: members[person].capabilities ?? [],
        agents: AGENTS.filter((agent) => agent.member.id === member.id && here.some((session) => session.agent.id === agent.id)).map((agent) => ({
          agent,
          live_sessions: here
            .filter((session) => session.agent.id === agent.id && (session.state === 'active' || session.state === 'idle'))
            .map((session) => ({id: session.id, host_kind: session.host_kind, started_at: session.started_at, state: session.state})),
        })),
        availability: person === 'raj' ? {away: true, until: '2027-01-06', next: null} : {away: false, until: null, next: null},
        load: {open, capacity},
        now: {items_in_progress: [], steps_running: [], claims_held: 0},
      };
    }),
  } as TeamView;
}

const teamRoutes: RouteModule = ({path, method, url, json, problem, scenario, world}) => {
  if (method !== 'GET') return false;
  const one = /^\/v1\/teams\/(team_[a-z]+)$/.exec(path);
  if (one) {
    const team = teams.find((candidate) => candidate.id === one[1]);
    return team ? (json(200, team), true) : (problem(404, 'not-found'), true);
  }
  if (path === '/v1/reports/team') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    const team = teams.find((candidate) => candidate.id === url.searchParams.get('team'));
    return team ? (json(200, viewOf(team, world)), true) : (problem(404, 'not-found'), true);
  }
  return false;
};

export default teamRoutes;
