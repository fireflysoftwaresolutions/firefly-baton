import {describe, expect, it} from 'vitest';
import type {AssigneeRef, DistributionPreview, DistributionUnit, PlanWork, WorkUnit} from 'baton-ui';
import {changeSentence, distributionSummary, peopleOnPlan, pickOptions, planContext, readerAction, unitRows, unitsMeta, type Reader} from './plan-model';

const person = (id: string, name: string, away: string | null = null): AssigneeRef => ({kind: 'person', member: {id, display_name: name}, team: null, agent: null, away_until: away});
const agent = (id: string, name: string, label: string): AssigneeRef => ({kind: 'agent', member: {id, display_name: name}, team: null, agent: {id: `agt_${id}`, host_kind: 'mcp:claude-ai', label}});
const team: AssigneeRef = {kind: 'team', member: null, team: {id: 'team_payments', name: 'Payments'}, agent: null};

const unit = (id: string, extra: Partial<WorkUnit> = {}): WorkUnit =>
  ({
    unit: `item:${id}`,
    kind: 'item',
    id,
    title: id,
    run: null,
    state: 'ready',
    responsible: null,
    accountable: {id: 'mbr_lea', display_name: 'Lea Park'},
    consulted: [],
    informed: [],
    overdue: false,
    take_requests_open: 0,
    version: 1,
    ...extra,
  }) as WorkUnit;

const lea: Reader = {id: 'mbr_lea', teams: new Set(['team_payments']), mayAssign: () => true, asked: new Set()};
const ben: Reader = {id: 'mbr_ben', teams: new Set(['team_payments']), mayAssign: () => false, asked: new Set()};

describe('unitRows', () => {
  it('indents the steps of a run under their item, with the step number from the run', () => {
    const work = {units: [unit('A'), unit('stp_1', {kind: 'step', unit: 'step:stp_1', title: 'Draft the summary', number: 7}), unit('B')]} as unknown as PlanWork;
    const rows = unitRows(work, new Map());
    expect(rows.map((row) => [row.unit.id, row.step])).toEqual([
      ['A', null],
      ['stp_1', 7],
      ['B', null],
    ]);
  });
});

describe('readerAction', () => {
  it('offers Assign… on nobody’s work to who may assign, and Ask to take it to everyone else', () => {
    expect(readerAction(unit('A'), lea)).toBe('assign');
    expect(readerAction(unit('A'), ben)).toBe('ask');
  });

  it('says You asked once the reader asked, and offers no action on work someone is doing', () => {
    expect(readerAction(unit('A'), {...ben, asked: new Set(['item:A'])})).toBe('asked');
    expect(readerAction(unit('A', {state: 'in_progress', responsible: null}), ben)).toBeNull();
    expect(readerAction(unit('S', {kind: 'step', state: 'running'}), lea)).toBeNull();
  });

  it('lets a team’s member take its work, and the responsible hand back their own', () => {
    expect(readerAction(unit('A', {responsible: team}), ben)).toBe('take');
    expect(readerAction(unit('A', {responsible: team}), {...ben, teams: new Set()})).toBeNull();
    expect(readerAction(unit('A', {state: 'backlog', responsible: person('mbr_ben', 'Ben Okafor')}), ben)).toBe('handback');
    expect(readerAction(unit('A', {responsible: agent('mbr_ben', 'Ben Okafor', 'Codex')}), ben)).toBe('handback');
    expect(readerAction(unit('A', {responsible: person('mbr_ana', 'Ana Ruiz')}), ben)).toBeNull();
  });
});

describe('peopleOnPlan', () => {
  it('lists each person in name order with their load, never by load, and the away date instead of it', () => {
    const work = {
      units: [unit('A', {responsible: person('mbr_raj', 'Raj Mehta', '2027-01-06')})],
      totals: {
        load: [
          {person: {id: 'mbr_raj', display_name: 'Raj Mehta'}, load: {open: 1, capacity: 5}},
          {person: {id: 'mbr_ana', display_name: 'Ana Ruiz'}, load: {open: 6, capacity: 5}},
          {person: {id: 'mbr_ben', display_name: 'Ben Okafor'}, load: {open: 3, capacity: 5}},
        ],
      },
    } as unknown as PlanWork;
    expect(peopleOnPlan(work)).toEqual([
      {id: 'mbr_ana', name: 'Ana Ruiz', load: '6 of 5', over: true, away: null},
      {id: 'mbr_ben', name: 'Ben Okafor', load: '3 of 5', over: false, away: null},
      {id: 'mbr_raj', name: 'Raj Mehta', load: '1 of 5', over: false, away: 'Away until Jan 6'},
    ]);
  });
});

describe('unitsMeta and planContext', () => {
  it('counts items, steps and the open ones with nobody on them', () => {
    const work = {units: [unit('A'), unit('B', {responsible: team}), unit('S', {kind: 'step', state: 'pending'}), unit('D', {state: 'done'})]} as unknown as PlanWork;
    expect(unitsMeta(work)).toBe('3 items and 1 step; 2 with nobody on them');
  });

  it('says who owns the plan and its approval to the owner, and who decides to everyone else', () => {
    const plan = {owner: {id: 'mbr_lea', display_name: 'Lea Park'}, state: 'approved', approved_version: 4, version: 4, settings: {milestone: {id: 'mst', name: 'Pricing proposal', due_date: '2027-01-15', state: 'open'}}} as never;
    expect(planContext(plan, 'mbr_lea', null)).toBe('Lea Park owns it, approved at version 4, for Pricing proposal due Jan 15');
    expect(planContext(plan, 'mbr_ben', null)).toBe('Lea Park owns it and decides who does what');
    expect(planContext({...(plan as object), state: 'superseded', superseded_by: 'P-x'} as never, 'mbr_ben', 'EU fee launch, phase 2')).toBe('Superseded by EU fee launch, phase 2');
  });
});

const dunit = (id: string, current: AssigneeRef | null, proposed: AssigneeRef | null, why: string, offered = true): DistributionUnit =>
  ({unit: unit(id, {title: `Work ${id}`, responsible: current}), current, proposed, why, offered, candidates: []}) as DistributionUnit;

describe('distributionSummary', () => {
  const preview = {
    units: [
      dunit('A', null, agent('mbr_ana', 'Ana Ruiz', 'Claude'), 'has research; free capacity 1'),
      dunit('B', null, person('mbr_lea', 'Lea Park'), 'has writing; free capacity 1'),
      dunit('C', null, null, 'No one with code has free capacity: Raj Mehta is away until Jan 6.'),
      dunit('D', person('mbr_ben', 'Ben Okafor'), null, 'work someone is doing changes hands only by a handoff.', false),
      dunit('E', person('mbr_ana', 'Ana Ruiz'), null, 'work someone is doing changes hands only by a handoff.', false),
      dunit('F', person('mbr_lea', 'Lea Park'), null, 'under Lea Park’s lock.', false),
    ],
  } as unknown as DistributionPreview;

  it('counts what it changes and names the people told', () => {
    const summary = distributionSummary(preview, new Map());
    expect(summary.changes.map((change) => change.unit)).toEqual(['item:A', 'item:B']);
    expect(summary.apply).toBe('Apply to 2 units');
    expect(summary.told).toEqual(['Ana Ruiz', 'Lea Park']);
    expect(summary.reasonLabel).toBe('Why, shown to the 2 people it changes');
  });

  it('keeps an override over the proposal, and leaves unplaced work with nobody', () => {
    const summary = distributionSummary(preview, new Map([['item:C', {key: 'person:mbr_cara', group: 'person', name: 'Cara Lind', sub: null, write: {member: 'mbr_cara'}}]]));
    expect(summary.changes.map((change) => [change.unit, change.responsible])).toEqual([
      ['item:A', {agent: 'agt_mbr_ana'}],
      ['item:B', {member: 'mbr_lea'}],
      ['item:C', {member: 'mbr_cara'}],
    ]);
    expect(summary.told).toEqual(['Ana Ruiz', 'Cara Lind', 'Lea Park']);
  });

  it('folds the work it leaves alone by why, naming each', () => {
    expect(distributionSummary(preview, new Map()).leftAlone).toEqual({
      heading: '3 units stay as they are',
      lines: ['Work D and Work E: work someone is doing changes hands only by a handoff.', 'Work F: under Lea Park’s lock.'],
    });
  });

  it('offers no apply when nothing changes', () => {
    const summary = distributionSummary({units: [preview.units[2]]} as unknown as DistributionPreview, new Map());
    expect(summary.changes).toEqual([]);
    expect(summary.apply).toBeNull();
  });
});

describe('changeSentence', () => {
  const entry = (via: string, to: string | null) => ({type: 'item.assigned', attribution: {member: {id: 'mbr_lea', display_name: 'Lea Park'}}, change: {via, assignee_to: to ? person(`mbr_${to}`, to) : null}}) as never;
  it('says who gave what to whom, in words', () => {
    expect(changeSentence(entry('assign', 'Ana Ruiz'), 'Interview two DE acquirers')).toBe('Lea Park gave Interview two DE acquirers to Ana Ruiz');
    expect(changeSentence(entry('distribution', 'Raj Mehta'), 'Fee cap tests')).toBe('Lea Park gave Fee cap tests to Raj Mehta in a distribution');
    expect(changeSentence(entry('hand_back', null), 'Fee elasticity')).toBe('Lea Park handed back Fee elasticity');
    expect(changeSentence(entry('take', null), 'Source review')).toBe('Lea Park took Source review');
    expect(changeSentence(entry('update', null), 'Source review')).toBe('Lea Park changed who does Source review');
  });
});

describe('pickOptions', () => {
  it('turns who may take a unit into people, the team and agents, with what each can do and their load', () => {
    const candidates = [
      {holder: person('mbr_ana', 'Ana Ruiz'), free_capacity: 1, load: {open: 4, capacity: 5}},
      {holder: person('mbr_raj', 'Raj Mehta', '2027-01-06'), free_capacity: 4, load: {open: 1, capacity: 5}},
      {holder: agent('mbr_ana', 'Ana Ruiz', 'Claude'), free_capacity: 1, load: {open: 1, capacity: 3}},
    ];
    const options = pickOptions(candidates as never, {
      capabilities: (id) => ({mbr_ana: ['research', 'writing'], agt_mbr_ana: ['research', 'review', 'writing']})[id] ?? [],
      team: {id: 'team_payments', name: 'Payments', members: 4},
    });
    expect(options.map((option) => [option.key, option.name, option.sub, option.away ?? null])).toEqual([
      ['person:mbr_ana', 'Ana Ruiz', 'Research and writing; 4 of 5 open', null],
      ['person:mbr_raj', 'Raj Mehta', '1 of 5 open', 'Away until Jan 6'],
      ['team:team_payments', 'Payments team', '4 members; the first to take it holds it', null],
      ['agent:agt_mbr_ana', 'Ana Ruiz · Claude', 'Research, review and writing; 1 of 3 open', null],
    ]);
    expect(options[3]).toMatchObject({person: 'Ana Ruiz', agent: 'Claude', write: {agent: 'agt_mbr_ana'}});
  });

  it('never offers the person herself as an agent (host_kind direct, D726)', () => {
    const direct = {...agent('mbr_ana', 'Ana Ruiz', ''), agent: {id: 'agt_ana_direct', host_kind: 'direct', label: ''}};
    const options = pickOptions([{holder: person('mbr_ana', 'Ana Ruiz'), free_capacity: 1, load: {open: 4, capacity: 5}}, {holder: direct, free_capacity: 1, load: {open: 0, capacity: 1}}] as never, {capabilities: () => [], team: null});
    expect(options.map((option) => option.key)).toEqual(['person:mbr_ana']);
  });
});
