import type {Lane, Run} from 'baton-ui';
import {session} from 'baton-ui/testing';
import {runStepFacts, sheetSubAgents} from './sub-agents';

const clock = (at: Date) => at.toISOString().slice(11, 16);
const lane = (id: string, label: string, extra: Partial<Lane> = {}): Lane => ({id, label, started_at: '2026-12-21T10:31:00Z', ...extra});

describe('a session’s sub-agents in its sheet (D932)', () => {
  it('names each running step of a run of the project by its number of the run’s steps, and no other step', () => {
    const step = (id: string, number: number, name: string, state: Run['steps'][number]['state']) => ({id, number, name, state}) as Run['steps'][number];
    const run = {id: 'run_paging', project: 'prj_payments', steps: [step('stp_1', 1, 'Plan', 'done'), step('stp_3', 3, 'Page the export', 'running'), step('stp_4', 4, 'Write the docs', 'running'), step('stp_5', 5, 'Review', 'pending')]} as Run;
    expect([...runStepFacts(run, 'prj_payments')]).toEqual([
      ['stp_3', {number: 3, name: 'Page the export', of: 4}],
      ['stp_4', {number: 4, name: 'Write the docs', of: 4}],
    ]);
    // A run of another project never stands for this project's step (R54.12).
    expect(runStepFacts(run, 'prj_ledger').size).toBe(0);
  });

  it('lists the live sub-agents whole with their step and scope, then the ended ones with how each ended, never an id', () => {
    const lanes = [
      lane('lan_1', 'test writer', {step: 'stp_3', scope_patterns: ['tests/refunds/**']}),
      lane('lan_2', 'fact finder', {started_at: '2026-12-21T10:38:00Z'}),
      lane('lan_3', 'docs writer', {ended_at: '2026-12-21T10:40:00Z', outcome: 'done'}),
      lane('lan_4', 'flaky runner', {ended_at: '2026-12-21T10:42:00Z', outcome: 'lost'}),
    ];
    const steps = new Map([['stp_3', {number: 3, name: 'Write tests', of: 5}]]);
    expect(sheetSubAgents(session({id: 's', lanes}), steps, clock)).toEqual({
      live: [
        {id: 'lan_1', label: 'test writer', doing: 'Write tests, step 3 of 5', scope: 'tests/refunds/**', since: 'since 10:31'},
        {id: 'lan_2', label: 'fact finder', doing: 'No step named', scope: null, since: 'since 10:38'},
      ],
      ended: [
        {id: 'lan_4', label: 'flaky runner', ended: 'Lost at 10:42'},
        {id: 'lan_3', label: 'docs writer', ended: 'Finished at 10:40'},
      ],
    });
  });
});
