import {capitalize, count, listOf, type Project, type Team, type TeamView} from 'baton-ui';

const WORK: Record<string, string> = {data: 'data analysis', research: 'research', writing: 'writing', review: 'review', software: 'software', code: 'software', design: 'design'};

/** "Research, writing and review": what a person can do, in words. */
export function canDo(capabilities: readonly string[]): string {
  const words = [...new Set(capabilities.map((one) => WORK[one] ?? one))];
  return words.length ? capitalize(listOf(words)) : 'Nothing listed yet';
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

/** "Led by Lea Park; 4 people and 4 agents, working in 3 projects". */
export function teamContext(view: TeamView, projects: readonly Project[]): string {
  const leads = view.rows.filter((row) => row.role === 'lead').map((row) => row.member.display_name);
  const agents = view.rows.reduce((sum, row) => sum + row.agents.length, 0);
  const owned = projects.filter((project) => project.team?.id === view.team.id && project.status !== 'archived').length;
  const led = leads.length ? `Led by ${listOf(leads)}; ` : '';
  return `${led}${count(view.rows.length, 'person', 'people')} and ${count(agents, 'agent')}, working in ${count(owned, 'project')}`;
}
