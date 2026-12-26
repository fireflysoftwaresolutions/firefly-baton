import {capitalize, count, isDirect, listOf, type Agent, type Project, type Team, type TeamView} from 'baton-ui';

/** Capability codes in words; any other code, such as code or an organization's own, reads as it is written (R46.1). */
const WORK: Record<string, string> = {data: 'data analysis', research: 'research', writing: 'writing', review: 'review', software: 'software', design: 'design'};

/** "Research, writing and review": what a person can do, in words. */
export function canDo(capabilities: readonly string[]): string {
  const words = [...new Set(capabilities.map((one) => WORK[one] ?? one))];
  return words.length ? capitalize(listOf(words)) : 'Nothing listed yet';
}

/**
 * The agent line (console.md, R46.4): "Can do code and review · runs on Codex CLI and Codex cloud", what its member set
 * it to do and its surfaces by their product names; either half alone when the other is empty, null when both are.
 */
export function agentLine(agent: Pick<Agent, 'capabilities' | 'surfaces'>): string | null {
  const can = agent.capabilities?.length ? `can do ${canDo(agent.capabilities).toLowerCase()}` : null;
  const runs = agent.surfaces?.length ? `runs on ${listOf(agent.surfaces)}` : null;
  const line = [can, runs].filter((part) => part !== null).join(' · ');
  return line ? capitalize(line) : null;
}

/** "4 of 5 open", over when the open work passes the capacity. Never time, and never a ranking. */
export function loadWords(load: {open: number; capacity: number}): {text: string; over: boolean} {
  return {text: `${load.open} of ${load.capacity} open`, over: load.open > load.capacity};
}

/** "Here", or "Away until Jan 6". */
export function availabilityWords(availability: TeamView['rows'][number]['availability']): {text: string; away: boolean} {
  if (!availability?.away) return {text: 'Here', away: false};
  return {text: availability.until ? `Away until ${shortDate(availability.until)}` : 'Away', away: true};
}

export function shortDate(date: string): string {
  const [year, month, day] = date.split('-').map(Number);
  return new Date(Date.UTC(year, month - 1, day)).toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC'});
}

/** "3 teams in Acme; every project belongs to one". */
export function teamsContext(teams: readonly Team[], organization: string): string {
  const live = teams.filter((team) => !team.archived);
  if (!live.length) return `${organization} has no teams yet`;
  return `${count(live.length, 'team')} in ${organization}; every project belongs to one`;
}

/**
 * The team's view with the person herself (host_kind direct: her console sign-in or her CLI outside an agent) taken
 * out of every row's agents: she is never one of them, so the page neither lists nor counts her (D726).
 */
export function withoutDirect(view: TeamView): TeamView {
  return {...view, rows: view.rows.map((row) => (row.agents.some((one) => isDirect(one.agent)) ? {...row, agents: row.agents.filter((one) => !isDirect(one.agent))} : row))};
}

/**
 * "Led by Lea Park; 4 people and 7 agents in its 3 projects" (R46.9, D530): the team's members, and only their agents
 * that ran a session in, or have open work in, the team's projects, each once; "in its projects" is part of the count.
 * With none: "Led by Cara Lind; 2 people and no agents in its projects".
 */
export function teamContext(view: TeamView, projects: readonly Project[]): string {
  const leads = view.rows.filter((row) => row.role === 'lead').map((row) => row.member.display_name);
  const agents = new Set(view.rows.flatMap((row) => row.agents.map((one) => one.agent.id))).size;
  const owned = projects.filter((project) => project.team?.id === view.team.id && project.status !== 'archived').length;
  const led = leads.length ? `Led by ${listOf(leads)}; ` : '';
  const people = count(view.rows.length, 'person', 'people');
  if (!agents) return `${led}${people} and no agents in its projects`;
  return `${led}${people} and ${count(agents, 'agent')} in its ${owned === 1 ? 'project' : `${owned} projects`}`;
}
