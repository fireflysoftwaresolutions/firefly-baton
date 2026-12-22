import {possessive, type Team} from 'baton-ui/core';

/** The contract's project key, without the `_local/` form a console never makes: up to 6 parts after the organization. */
const KEY = /^[a-z0-9._-]+(\/[a-z0-9._-]+){1,6}$/;

/** "acme/fee-pricing-study-2026": the organization's key, a slash and the name in lowercase with dashes. */
export function keyFromName(organization: string, name: string): string {
  const slug = name
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return `${organization}/${slug}`;
}

/** What is wrong with a key, in the words the field shows, or null when the contract accepts it. */
export function keyProblem(key: string): string | null {
  return KEY.test(key) && key.length <= 200 ? null : 'Use lowercase letters, digits, dots, dashes and underscores, as acme/fee-pricing.';
}

/** The teams the reader may make a project for (R58.1, D186): every team for an admin, a lead's own otherwise. */
export function creatableTeams(teams: readonly Team[], readerId: string | null, admin: boolean): Team[] {
  return teams
    .filter((team) => !team.archived && (admin || (team.members ?? []).some((one) => one.member.id === readerId && one.role === 'lead')))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** Who maintains the new project and who contributes, as the dialog says it before creating. */
export function maintainersLine(team: Team, readerId: string | null): string {
  const leads = (team.members ?? []).some((one) => one.member.id === readerId && one.role === 'lead');
  return `${leads ? 'You and the other leads' : 'The leads'} of the ${team.name} team are its maintainers, and its members are contributors.`;
}

/** The time zones to choose from: the organization's first, named as its own, then the others in their order. */
export function timeZoneChoices(organizationZone: string, organization: string, zones: readonly string[]): {value: string; label: string}[] {
  return [{value: organizationZone, label: `${organizationZone} (${possessive(organization)})`}, ...zones.filter((zone) => zone !== organizationZone).map((zone) => ({value: zone, label: zone}))];
}
