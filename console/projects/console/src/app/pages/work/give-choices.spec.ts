import type {BoardLane, Member, ProjectGrant, Team} from 'baton-ui';
import {givePeople, giveTeams, type GiveSources} from './give-choices';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const raj = {id: 'mbr_raj', display_name: 'Raj Mehta'};
const tom = {id: 'mbr_tom', display_name: 'Tom Nguyen'};
const gone = {id: 'mbr_gone', display_name: 'Former Member'};

const lane = (holder: BoardLane['holder'], key: string, kind: 'person' | 'team', load: BoardLane['load'], open = 0): BoardLane =>
  ({key, kind, holder, load, cells: [{column: 'todo', cards: Array.from({length: open}, (_, index) => ({id: `T-${key}${index}`, state: 'ready'}))}]}) as unknown as BoardLane;
const member = (ref: {id: string; display_name: string}, extra: Partial<Member> = {}): Member => ({...ref, kind: 'person', status: 'active', org_role: 'member', capacity: 5, version: 1, ...extra}) as Member;

function sources(extra: Partial<GiveSources> = {}): GiveSources {
  return {
    lanes: [
      lane({kind: 'person', member: lea, team: null, agent: null}, 'person:mbr_lea', 'person', {open: 4, capacity: 5}),
      lane({kind: 'person', member: raj, team: null, agent: null, away_until: '2027-01-06'}, 'person:mbr_raj', 'person', {open: 1, capacity: 5}),
      lane({kind: 'team', member: null, team: {id: 'team_payments', name: 'Payments'}, agent: null}, 'team:team_payments', 'team', null, 1),
    ],
    team: {id: 'team_payments', name: 'Payments'},
    teams: [{id: 'team_payments', name: 'Payments', archived: false, version: 1, members: [{member: lea, role: 'lead'}, {member: ana, role: 'member'}, {member: raj, role: 'member'}, {member: gone, role: 'member'}]}] as unknown as Team[],
    grants: [{member: tom, role: 'contributor'}, {member: {id: 'mbr_vic', display_name: 'Vic Viewer'}, role: 'viewer'}] as unknown as ProjectGrant[],
    members: new Map<string, Member>([...[lea, ana, raj, tom].map((one) => [one.id, member(one)] as const), [gone.id, member(gone, {status: 'deactivated'})] as const]),
    holder: null,
    readerId: lea.id,
    ...extra,
  };
}

describe('who Give to… offers, on the board and on a plan', () => {
  it('offers the project’s people in name order: lanes with their load, the team and its grants, the reader marked', () => {
    expect(givePeople(sources())).toEqual([
      {id: 'mbr_ana', name: 'Ana Ruiz', open: 0, capacity: 5, away: null, you: false},
      {id: 'mbr_lea', name: 'Lea Park', open: 4, capacity: 5, away: null, you: true},
      {id: 'mbr_raj', name: 'Raj Mehta', open: 1, capacity: 5, away: 'Jan 6', you: false},
      // A contributor with nothing open; a viewer and a deactivated member are never offered.
      {id: 'mbr_tom', name: 'Tom Nguyen', open: 0, capacity: 5, away: null, you: false},
    ]);
  });

  it('offers whoever has it now, also when they are outside the team and the grants', () => {
    const cara = {id: 'mbr_cara', display_name: 'Cara Lind'};
    expect(givePeople(sources({holder: cara})).map((one) => one.name)).toContain('Cara Lind');
  });

  it('offers the project’s team with its size and the open work in its lane', () => {
    expect(giveTeams(sources())).toEqual([{id: 'team_payments', name: 'Payments team', size: 4, laneOpen: 1}]);
    // Without the board's lanes the team's lane is not known: the dialog then says its size only.
    expect(giveTeams(sources({lanes: []}))).toEqual([{id: 'team_payments', name: 'Payments team', size: 4, laneOpen: null}]);
  });
});
