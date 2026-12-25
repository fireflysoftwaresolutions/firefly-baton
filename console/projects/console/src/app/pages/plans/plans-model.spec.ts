import type {Plan} from 'baton-ui';
import {approvalLine, coverageWords, planChipState, planOutline, plansContext, shortSha} from './plans-model';

const plan = (extra: Partial<Plan>): Plan => ({id: 'P-1', kind: 'spec', title: 'Refunds redesign', state: 'draft', version: 5, sha256: '9a7def9e1c2b', created_at: '2026-12-01T09:00:00Z', updated_at: '2026-12-21T08:00:00Z', ...extra});
const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const revision = (version: number, approval_reset_from: number | null) => ({version, approval_reset_from});

describe('plans model', () => {
  it('says in words what the state of a plan means', () => {
    expect(approvalLine(plan({state: 'approved', version: 2, approved_version: 2, approved_by: lea}))).toBe('Approved at version 2 by Lea Park.');
    expect(approvalLine(plan({}))).toBe('A draft: no version is approved yet.');
    expect(approvalLine(plan({state: 'superseded', superseded_by: 'P-2'}))).toBe('Superseded by P-2.');
    expect(approvalLine(plan({kind: 'doc', state: null}))).toBe('A doc has versions and no approval.');
    expect(planChipState(plan({kind: 'doc', state: null}))).toBe('doc');
  });

  // AC-101: approved at version 2 (the approval writes version 3), then version 4 changed the text. The server clears
  // approved_version on that reset, so the line reads the newest revision that reset an approval.
  it('says a plan whose approval a revision reset is a draft again, from that revision', () => {
    const reset = [revision(4, 2), revision(3, null), revision(2, null)];
    expect(approvalLine(plan({version: 4}), reset)).toBe('A draft again: version 4 changed the text approved at version 2, so it needs a new approval.');
    // A later draft edit changes nothing: version 4 is still the one that reset the approval.
    expect(approvalLine(plan({version: 5}), [revision(5, null), ...reset])).toBe('A draft again: version 4 changed the text approved at version 2, so it needs a new approval.');
    // A new approval replaces the line; a plan never approved stays a plain draft.
    expect(approvalLine(plan({state: 'approved', version: 5, approved_version: 4, approved_by: lea}), [revision(5, null), ...reset])).toBe('Approved at version 4 by Lea Park.');
    expect(approvalLine(plan({version: 3}), [revision(3, null), revision(2, null)])).toBe('A draft: no version is approved yet.');
  });

  it('counts the plans and names what needs a look: work with nobody on it, or a plan that is a draft again', () => {
    const launch = plan({id: 'P-1', title: 'EU fee launch plan', state: 'approved', approved_version: 5});
    const research = plan({id: 'P-2', title: 'Market and desk research, EU', approved_version: null});
    const notes = plan({id: 'P-3', title: 'Launch notes', kind: 'doc', state: null});
    const coverage = new Map([['P-1', {units: 14, nobody: 4}], ['P-2', {units: 3, nobody: 0}]]);
    expect(plansContext([launch, research, notes], 'EU fee launch', coverage)).toBe('3 plans in EU fee launch; 1 has work with nobody on it');
    expect(plansContext([plan({}), notes], 'Payments', new Map(), new Set(['P-1']))).toBe('2 plans in Payments; Refunds redesign is a draft again');
    expect(plansContext([plan({}), notes], 'Payments', new Map(), new Set())).toBe('2 plans in Payments');
    expect(plansContext([notes], 'Payments', new Map())).toBe('1 plan in Payments');
    expect(plansContext([], 'Payments', new Map())).toBe('Payments has no plans yet');
  });

  it('says for each plan whether everyone has their part', () => {
    expect(coverageWords(plan({id: 'P-1'}), {units: 14, nobody: 4}, null)).toEqual({text: '4 of 14 with nobody', warn: true});
    expect(coverageWords(plan({id: 'P-1'}), {units: 3, nobody: 0}, null)).toEqual({text: 'Everyone has their part', warn: false});
    expect(coverageWords(plan({kind: 'doc', state: null}), undefined, null)).toEqual({text: 'A document holds no work', warn: false});
    expect(coverageWords(plan({state: 'superseded', superseded_by: 'P-9'}), undefined, 'Refunds redesign')).toEqual({text: 'Moved to Refunds redesign', warn: false});
    expect(coverageWords(plan({}), undefined, null)).toEqual({text: 'Not counted yet', warn: false});
  });

  it('outlines a body by its headings with the ids the body renders', () => {
    expect(planOutline('# Refunds\n\n## Summary\n\ntext\n\n## Requirements\n\n### R4 Refunds follow the payment\n\n#### Deep')).toEqual([
      {id: 'refunds', text: 'Refunds', level: 2},
      {id: 'summary', text: 'Summary', level: 3},
      {id: 'requirements', text: 'Requirements', level: 3},
    ]);
  });

  it('shortens hashes for reading', () => {
    expect(shortSha('9a7def9e1c2b3a4d')).toBe('9a7def9e…');
  });
});
