// Teams of Acme for the team pages: one team, and its view with each person's role, capabilities, agents, load and
// availability (reportTeam). Loads count open work against capacity, never time.
import type {Team, TeamView} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule} from '../server.ts';
import {members, teams, type Person} from '../world.ts';

const LOADS: Partial<Record<Person, [number, number]>> = {ana: [4, 5], ben: [3, 5], cara: [2, 4], lea: [4, 5], raj: [1, 5], tom: [0, 5]};
const AGENTS: Partial<Record<Person, {label: string; host: string; live?: string}[]>> = {
  lea: [{label: 'Claude Cowork', host: 'claude', live: 'ses_lea_cowork'}],
  ana: [
    {label: 'Claude', host: 'claude', live: 'ses_ana_claude'},
    {label: 'Claude Code', host: 'claude_code', live: 'ses_ana_drafts'},
  ],
  ben: [{label: 'Codex', host: 'codex', live: 'ses_ben_volumes'}],
  cara: [{label: 'Claude Code', host: 'claude_code', live: 'ses_cara_caps'}],
  raj: [{label: 'Claude Code', host: 'claude_code'}],
};
const personOf = (id: string) => (Object.keys(members) as Person[]).find((one) => members[one].id === id)!;

function viewOf(team: Team): TeamView {
  return {
    team: {id: team.id, name: team.name},
    rows: (team.members ?? []).map(({member, role}) => {
      const person = personOf(member.id);
      const [open, capacity] = LOADS[person] ?? [0, 5];
      return {
        member,
        role,
        capabilities: members[person].capabilities ?? [],
        agents: (AGENTS[person] ?? []).map((agent, index) => ({
          agent: {id: `agt_${person}_${index}`, member, host_kind: agent.host, label: agent.label, version: 1},
          live_sessions: agent.live ? [{id: agent.live, host_kind: agent.host, started_at: '2026-12-21T09:00:00Z', state: 'active' as const}] : [],
        })),
        availability: person === 'raj' ? {away: true, until: '2027-01-06', next: null} : {away: false, until: null, next: null},
        load: {open, capacity},
        now: {items_in_progress: [], steps_running: [], claims_held: 0},
      };
    }),
  } as TeamView;
}

const teamRoutes: RouteModule = ({path, method, url, json, problem, scenario}) => {
  if (method !== 'GET') return false;
  const one = /^\/v1\/teams\/(team_[a-z]+)$/.exec(path);
  if (one) {
    const team = teams.find((candidate) => candidate.id === one[1]);
    return team ? (json(200, team), true) : (problem(404, 'not-found'), true);
  }
  if (path === '/v1/reports/team') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    const team = teams.find((candidate) => candidate.id === url.searchParams.get('team'));
    return team ? (json(200, viewOf(team)), true) : (problem(404, 'not-found'), true);
  }
  return false;
};

export default teamRoutes;
