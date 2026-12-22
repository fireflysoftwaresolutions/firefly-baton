import type {Team} from 'baton-ui';
import {creatableTeams, keyFromName, keyProblem, maintainersLine, timeZoneChoices} from './new-project-model';

const team = (id: string, name: string, leads: string[], members: string[] = []): Team =>
  ({
    id,
    name,
    archived: false,
    version: 1,
    members: [...leads.map((one) => ({member: {id: one, display_name: one}, role: 'lead'})), ...members.map((one) => ({member: {id: one, display_name: one}, role: 'member'}))],
  }) as Team;

describe('new project model', () => {
  it('makes the key from the organization and the name, lowercase with dashes', () => {
    expect(keyFromName('acme', 'Fee pricing study 2026')).toBe('acme/fee-pricing-study-2026');
    expect(keyFromName('acme', '  Études de prix — Q1 ')).toBe('acme/etudes-de-prix-q1');
    expect(keyFromName('acme', '')).toBe('acme/');
  });

  it('accepts a key as the contract does and says how to write one that is not', () => {
    expect(keyProblem('acme/fee-pricing-study-2026')).toBeNull();
    expect(keyProblem('acme/fees/eu/2026_q1.v2')).toBeNull();
    const hint = 'Use lowercase letters, digits, dots, dashes and underscores, as acme/fee-pricing.';
    expect(keyProblem('acme/Fee pricing')).toBe(hint);
    expect(keyProblem('acme/')).toBe(hint);
    expect(keyProblem('fee-pricing')).toBe(hint);
    // Up to 6 parts after the organization.
    expect(keyProblem('acme/a/b/c/d/e/f')).toBeNull();
    expect(keyProblem('acme/a/b/c/d/e/f/g')).toBe(hint);
  });

  it('offers a lead their own teams and an admin every team that is not archived', () => {
    const payments = team('team_payments', 'Payments', ['mbr_lea'], ['mbr_ana']);
    const ledger = team('team_ledger', 'Ledger', ['mbr_cara']);
    const old = {...team('team_old', 'Old', ['mbr_lea']), archived: true} as Team;
    expect(creatableTeams([payments, ledger, old], 'mbr_lea', false).map((one) => one.id)).toEqual(['team_payments']);
    expect(creatableTeams([payments, ledger, old], 'mbr_ana', false)).toEqual([]);
    expect(creatableTeams([payments, ledger, old], 'mbr_omar', true).map((one) => one.id)).toEqual(['team_ledger', 'team_payments']);
  });

  it('says who maintains the new project, the reader first when they lead the team', () => {
    const payments = team('team_payments', 'Payments', ['mbr_lea']);
    expect(maintainersLine(payments, 'mbr_lea')).toBe('You and the other leads of the Payments team are its maintainers, and its members are contributors.');
    expect(maintainersLine(payments, 'mbr_omar')).toBe('The leads of the Payments team are its maintainers, and its members are contributors.');
  });

  it('offers the organization’s time zone first, named as its own, then every other zone once', () => {
    const choices = timeZoneChoices('Europe/Madrid', 'Acme', ['America/New_York', 'Europe/Madrid', 'UTC']);
    expect(choices).toEqual([
      {value: 'Europe/Madrid', label: 'Europe/Madrid (Acme’s)'},
      {value: 'America/New_York', label: 'America/New_York'},
      {value: 'UTC', label: 'UTC'},
    ]);
  });
});
