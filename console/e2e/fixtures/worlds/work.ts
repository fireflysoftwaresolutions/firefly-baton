// The work of EU fee launch at the fixture moment (D136), as the work board reads it: a mixed team of research,
// writing, data and software, each agent named with its person. Test data only.
import type {AssigneeRef, BoardCard} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {AGENTS, agentRef, members, ref, teams, type AgentKey, type Person} from '../world.ts';

type State = BoardCard['state'];

/** Who is responsible: a person, an agent with its person (one of world.ts's AGENTS), a team, or nobody yet. */
type Who = {person: Person; agent?: AgentKey} | {team: 'payments'} | null;

export function assignee(who: Who): AssigneeRef | null {
  if (!who) return null;
  if ('team' in who) return {kind: 'team', member: null, team: {id: teams[0].id, name: teams[0].name}, agent: null};
  const away = who.person === 'raj' ? '2027-01-06' : null;
  if (who.agent) {
    if (AGENTS[who.agent].member.id !== members[who.person].id) throw new Error(`${who.agent} is not ${who.person}'s agent`);
    return {kind: 'agent', member: ref(who.person), team: null, agent: agentRef(who.agent), away_until: away};
  }
  return {kind: 'person', member: ref(who.person), team: null, agent: null, away_until: away};
}

/** The moves an item's state machine allows from a state (R57.7), as the board offers them. */
export const MOVES: Record<State, BoardCard['moves']> = {
  backlog: [{event: 'refine', to: 'ready', needs_reason: false}],
  ready: [
    {event: 'start', to: 'in_progress', needs_reason: false},
    {event: 'defer', to: 'backlog', needs_reason: false},
  ],
  in_progress: [
    {event: 'submit', to: 'in_review', needs_reason: false},
    {event: 'block', to: 'blocked', needs_reason: true},
    {event: 'release', to: 'ready', needs_reason: false},
  ],
  blocked: [{event: 'unblock', to: 'in_progress', needs_reason: false}],
  in_review: [
    {event: 'done', to: 'done', needs_reason: false},
    {event: 'request_changes', to: 'in_progress', needs_reason: true},
  ],
  done: [],
  canceled: [{event: 'reopen', to: 'ready', needs_reason: true}],
};

interface Seed {
  id: string;
  title: string;
  type: 'research' | 'writing' | 'analysis' | 'software';
  state: State;
  who: Who;
  due?: string;
  overdue?: boolean;
  steps?: [number, number];
  marks?: BoardCard['marks'];
  lock?: Person;
  milestone: 'Pricing proposal' | 'Public launch';
  priority?: BoardCard['priority'];
  labels?: string[];
  blockedBy?: string[];
  /** Who asks to take it (an open take request). */
  take?: Person;
}

type Source = NonNullable<BoardCard['source']>;
const SOURCES: Record<string, Source> = {
  benchmarks: {id: 'src_benchmarks', kind: 'corpus', name: 'EU fee benchmarks'},
  report: {id: 'src_pricing', kind: 'documents', name: 'EU fee report.docx'},
  orders: {id: 'src_orders', kind: 'dataset', name: 'sales.orders'},
  engine: {id: 'src_fee_engine', kind: 'git', name: 'acme/fee-engine'},
};
const SOURCE_OF: Record<Seed['type'], Source> = {research: SOURCES['benchmarks'], writing: SOURCES['report'], analysis: SOURCES['orders'], software: SOURCES['engine']};

const MILESTONES = {
  'Pricing proposal': {id: 'mst_pricing', name: 'Pricing proposal', due_date: '2027-01-15', state: 'open' as const},
  'Public launch': {id: 'mst_launch', name: 'Public launch', due_date: '2027-02-02', state: 'open' as const},
};

const SEEDS: Seed[] = [
  {id: 'RS-ii8vx2k4m9pq', title: 'EU fee benchmarks', type: 'research', state: 'in_progress', who: {person: 'ana', agent: 'ana-claude'}, steps: [5, 8], due: '2027-01-09', marks: [{mark: 'source_changed', because: 'DE fees', since: '2026-12-21T09:20:00Z', result: {id: 'res_de_fees', kind: 'finding', title: 'DE fees'}}], lock: 'ana', milestone: 'Pricing proposal', priority: 'high', labels: ['benchmarks', 'de', 'fr']},
  {id: 'RS-ii8w0a1mzk3d', title: 'Interview two DE acquirers', type: 'research', state: 'ready', who: {person: 'ana'}, due: '2026-12-20', overdue: true, milestone: 'Pricing proposal', labels: ['de']},
  {id: 'RS-ii8w0b7qnv5c', title: 'Source review for FR fees', type: 'research', state: 'ready', who: null, take: 'ana', milestone: 'Pricing proposal', labels: ['fr']},
  {id: 'RS-ii8w0a9hcn2x', title: 'Desk research', type: 'research', state: 'done', who: {person: 'ana', agent: 'ana-claude'}, milestone: 'Pricing proposal'},
  {id: 'DOC-ii8w0c3fbyxa', title: '3 Fees by country', type: 'writing', state: 'in_progress', who: {person: 'lea', agent: 'lea-cowork'}, due: '2027-01-09', lock: 'lea', milestone: 'Pricing proposal', labels: ['report']},
  {id: 'DOC-ii8w0c8hd2lm', title: '2 Market size', type: 'writing', state: 'in_review', who: {person: 'lea'}, due: '2027-01-07', milestone: 'Pricing proposal', labels: ['report']},
  {id: 'DOC-ii8w0cbx4twn', title: '4 Recommendation', type: 'writing', state: 'ready', who: {team: 'payments'}, due: '2027-01-14', milestone: 'Pricing proposal', labels: ['report']},
  {id: 'DOC-ii8w0bz1ksqe', title: '1 Summary', type: 'writing', state: 'done', who: {person: 'lea'}, milestone: 'Pricing proposal'},
  {id: 'DAT-ii8w0d9kq2re', title: 'EU fee volumes', type: 'analysis', state: 'in_progress', who: {person: 'ben', agent: 'ben-codex'}, due: '2027-01-08', marks: [{mark: 'input_changed', because: 'sales.orders v13', since: '2026-12-21T09:40:00Z', result: {id: 'res_volumes', kind: 'analysis', title: 'EU fee volumes'}}], lock: 'ben', milestone: 'Pricing proposal', priority: 'high', labels: ['volumes']},
  // Due after its milestone of Jan 15 (R58.6): the board and the overview say so.
  {id: 'DAT-ii8w0dq7yb4e', title: 'Volume check for NL', type: 'analysis', state: 'in_progress', who: {person: 'ben'}, due: '2027-01-19', milestone: 'Pricing proposal', labels: ['nl']},
  {id: 'DAT-ii8w0dmw3vxa', title: 'Fee elasticity by segment', type: 'analysis', state: 'backlog', who: {person: 'ben'}, milestone: 'Public launch'},
  {id: 'F-ii8w0f5tz7mo', title: 'Cap EU fees in the fee engine', type: 'software', state: 'blocked', who: {person: 'cara', agent: 'cara-code'}, blockedBy: ['DAT-ii8w0d9kq2re'], due: '2027-01-15', milestone: 'Public launch', labels: ['caps']},
  {id: 'F-ii8w0g2pk8rt', title: 'Fee caps API docs', type: 'writing', state: 'in_review', who: {person: 'cara'}, due: '2027-01-16', milestone: 'Public launch'},
  {id: 'F-ii8w0fqy8nb2', title: 'Fee cap tests for DE and NL', type: 'software', state: 'ready', who: {person: 'raj'}, due: '2027-01-12', milestone: 'Public launch', labels: ['caps', 'tests']},
];

/** The cards of EU fee launch, fresh for each reset; a move changes them in place. */
export function buildWorkCards(): BoardCard[] {
  return SEEDS.map((seed, index) => ({
    id: seed.id,
    title: seed.title,
    type: seed.type,
    source: seed.id.startsWith('F-') ? SOURCES['engine'] : SOURCE_OF[seed.type],
    state: seed.state,
    responsible: assignee(seed.who),
    lock_holder: seed.lock && seed.who && 'person' in seed.who && seed.who.person !== seed.lock ? ref(seed.lock) : null,
    priority: seed.priority ?? 'normal',
    due_date: seed.due ?? null,
    overdue: !!seed.overdue,
    // As the server computes it (work/application/bodies.py): due later than its milestone's own due date.
    due_after_milestone: !!seed.due && seed.due > MILESTONES[seed.milestone].due_date,
    blocked_by: seed.blockedBy ?? [],
    milestone: MILESTONES[seed.milestone],
    plan: seed.milestone === 'Pricing proposal' ? {id: 'P-ii8w0plan01', title: 'EU fee launch plan'} : null,
    labels: (seed.labels ?? []).slice(0, 2),
    more_labels: Math.max(0, (seed.labels ?? []).length - 2),
    steps: seed.steps ? {done: seed.steps[0], counted: seed.steps[1]} : null,
    marks: seed.marks ?? [],
    // Whether the reader asked is set per reader by the board route; who asks is the same for every reader (D403).
    take_requested: false,
    take_requested_by: seed.take ? ref(seed.take) : null,
    rank: String(index).padStart(4, '0'),
    version: 3,
    moves: MOVES[seed.state],
  }));
}

/** Who holds a lock on the item, for refusals of lane moves: "Ana’s Claude". */
export function lockOf(id: string): string | null {
  const seed = SEEDS.find((one) => one.id === id);
  if (!seed?.lock) return null;
  const agent = seed.who && 'agent' in seed.who && seed.who.agent ? AGENTS[seed.who.agent].label : null;
  const first = members[seed.lock].display_name.split(' ')[0];
  return agent ? `${first}’s ${agent}` : first;
}

/** The board's WIP limits by column (R57.6) and their version, which putBoardLimits checks. */
export const INITIAL_LIMITS: Partial<Record<State, number>> = {in_progress: 3, in_review: 4};

/** The limits per lane: In progress takes at most 2 cards on any one lane, so Ben's two analyses fill his. */
export const INITIAL_LANE_LIMITS: Partial<Record<State, number>> = {in_progress: 2};

export const workState: {cards: BoardCard[]; limits: Partial<Record<State, number>>; laneLimits: Partial<Record<State, number>>; limitsVersion: number} = {
  cards: buildWorkCards(),
  limits: {...INITIAL_LIMITS},
  laneLimits: {...INITIAL_LANE_LIMITS},
  limitsVersion: 3,
};
