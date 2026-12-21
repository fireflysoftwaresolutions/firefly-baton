import type {Plan} from 'baton-ui';
import {approvalLine, planChipState, planOutline, plansAnswer, shortSha} from './plans-model';

const plan = (extra: Partial<Plan>): Plan => ({id: 'P-1', kind: 'spec', title: 'Refunds redesign', state: 'draft', version: 5, sha256: '9a7def9e1c2b', created_at: '2026-12-01T09:00:00Z', updated_at: '2026-12-21T08:00:00Z', ...extra});
const lea = {id: 'mbr_lea', display_name: 'Lea Park'};

describe('plans model', () => {
  it('says in words what the state of a plan means', () => {
    expect(approvalLine(plan({approved_version: 4, approved_by: lea}))).toBe('Approved at version 4 by Lea Park. Version 5 changed the body, so it is a draft again.');
    expect(approvalLine(plan({state: 'approved', version: 2, approved_version: 2, approved_by: lea}))).toBe('Approved at version 2 by Lea Park.');
    expect(approvalLine(plan({}))).toBe('A draft: no version is approved yet.');
    expect(approvalLine(plan({state: 'superseded', superseded_by: 'P-2'}))).toBe('Superseded by P-2.');
    expect(approvalLine(plan({kind: 'doc', state: null}))).toBe('A doc has versions and no approval.');
    expect(planChipState(plan({kind: 'doc', state: null}))).toBe('doc');
  });

  it('answers with the plans listed by state', () => {
    const plans = [plan({}), plan({state: 'approved'}), plan({state: 'superseded'}), plan({kind: 'doc', state: null})];
    expect(plansAnswer(plans, 'Payments', false)).toBe('4 plans in Payments: 1 approved, 1 draft, 1 superseded and 1 doc.');
    expect(plansAnswer([plan({}), plan({})], 'Payments', false)).toBe('2 plans in Payments: 2 drafts.');
    expect(plansAnswer([], 'Payments', false)).toBe('No plans in Payments yet.');
    expect(plansAnswer([], 'Payments', true)).toBe('No plans match these filters.');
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
