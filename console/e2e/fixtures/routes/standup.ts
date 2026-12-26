// History's Standup view (reportStandup, R31.2): what each person of EU fee launch closed, started, blocked, recorded,
// handed over and noted on a day, with the titles map that names every id (D937, D946). Friday December 18 is the
// design's day; Thursday December 17 carries long content (a long group, a long note, long titles); today, Monday
// December 21, has one entry so far; every other day is empty. Across projects, Ana also worked in Fee pricing study.
import type {SessionLogLine, StandupReport, StandupTitle} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {AGENTS, ref, teams, type AgentKey, type Person} from '../world.ts';

type Entry = StandupReport['entries'][number];
const LAUNCH = 'prj_eu_fee_launch';
const STUDY = 'prj_fee_study';

const item = (title: string, item_type: string, item_state: NonNullable<StandupTitle['item_state']>): StandupTitle => ({kind: 'item', title, item_type, item_state});
const result = (title: string, result_kind: NonNullable<StandupTitle['result_kind']>): StandupTitle => ({kind: 'result', title, result_kind});

function note(person: Person, agent: AgentKey, at: string, text: string, extra: Partial<SessionLogLine> = {}): SessionLogLine {
  const {member: _member, ...agentRef} = AGENTS[agent];
  return {
    id: `sll_${person}_${at.slice(8, 10)}${at.slice(11, 13)}`,
    project: LAUNCH,
    attribution: {member: ref(person), agent: agentRef, device: AGENTS[agent].device, session: null, trust: 'mcp_connector', at},
    outcome: {text, author: ref(person)},
    commits: [],
    at,
    ...extra,
  };
}

const entry = (person: Person | null, extra: Partial<Entry>, project = LAUNCH): Entry => ({
  member: person ? ref(person) : null,
  project,
  closed: [],
  started: [],
  blocked: [],
  results: [],
  handoffs: [],
  session_lines: [],
  ...extra,
});

const TITLES: Record<string, StandupTitle> = {
  'RS-ii8w0a9hcn2x': item('Desk research', 'research', 'done'),
  'RS-ii8vx2k4m9pq': item('EU fee benchmarks', 'research', 'in_progress'),
  'DAT-ii8w0d9kq2re': item('EU fee volumes', 'analysis', 'in_progress'),
  'DAT-ii8w0dq7yb4e': item('Volume check for NL', 'analysis', 'in_progress'),
  'F-ii8w0g2pk8rt': item('Fee caps API docs', 'feature', 'in_review'),
  'F-ii8w0f5tz7mo': item('Cap EU fees in the fee engine', 'feature', 'blocked'),
  'DOC-ii8w0bz1ksqe': item('1 Summary', 'document', 'done'),
  'DOC-ii8w0c3fbyxa': item('3 Fees by country', 'document', 'in_progress'),
  'RS-ii8w0survey1': item('Fee survey of card issuers', 'research', 'done'),
  res_orders_v11: result('sales.orders, version 11', 'dataset_version'),
  res_report_v3: result('EU fee report.docx, version 3', 'document_version'),
  hof_fact_check_de: {kind: 'handoff', title: 'Fact check of DE fees', handoff_state: 'accepted', sender: ref('ana'), receiver: ref('ben')},
};

/** Friday, December 18: the design's four cards, and Ana's research in Fee pricing study across projects. */
function friday(): Entry[] {
  return [
    entry('ana', {
      closed: ['RS-ii8w0a9hcn2x'],
      started: ['RS-ii8vx2k4m9pq'],
      handoffs: ['hof_fact_check_de'],
      session_lines: [note('ana', 'ana-claude', '2026-12-18T16:05:00Z', 'Desk research done: 14 entries in EU fee benchmarks, version 3. Next: fact checks for DE and FR.')],
    }),
    entry('ana', {closed: ['RS-ii8w0survey1']}, STUDY),
    entry('ben', {
      started: ['DAT-ii8w0d9kq2re', 'DAT-ii8w0dq7yb4e'],
      results: ['res_orders_v11'],
      session_lines: [note('ben', 'ben-codex', '2026-12-18T15:40:00Z', 'Loaded sales.orders v11; the EU volumes run on the new partitions. Next: the NL volume check.')],
    }),
    entry('cara', {
      started: ['F-ii8w0g2pk8rt'],
      blocked: ['F-ii8w0f5tz7mo'],
      session_lines: [
        note('cara', 'cara-code', '2026-12-18T17:10:00Z', 'The DE cap rule is written; blocked until the fee caps API docs are reviewed.', {
          place: {source: {id: 'src_fee_engine', kind: 'git', name: 'fee-engine'}, part: {kind: 'branch', label: 'feat/eu-fee-caps'}},
          commits: ['4b1c2d9e8f7a6b5c'],
        }),
      ],
    }),
    entry('lea', {
      closed: ['DOC-ii8w0bz1ksqe'],
      started: ['DOC-ii8w0c3fbyxa'],
      results: ['res_report_v3'],
      session_lines: [
        note('lea', 'lea-cowork', '2026-12-18T14:20:00Z', 'Summary approved; drafting 3 Fees by country from the DE and FR findings.', {
          place: {source: {id: 'src_pricing', kind: 'documents', name: 'Pricing'}, part: {kind: 'document', label: 'EU fee report.docx'}},
        }),
      ],
    }),
  ];
}

/** Thursday, December 17: a group longer than eight entries, a long note, long titles, and an entry with no member. */
function thursday(titles: Record<string, StandupTitle>): Entry[] {
  const closed = Array.from({length: 22}, (_, index) => `RS-ii8w0long${String(index + 1).padStart(2, '0')}`);
  closed.forEach((id, index) => {
    titles[id] = item(`Fact check of the card fees one issuer charges in ${['Germany', 'France', 'the Netherlands', 'Spain', 'Italy', 'Belgium'][index % 6]}, with the sources and the date each was read, number ${index + 1}`, 'research', 'done');
  });
  const long = 'Read the fee schedules of the twelve largest card issuers in Germany and France, checked each against the regulator’s published caps, and wrote down where a schedule and the cap disagree. '.repeat(3);
  return [
    entry('ana', {closed, session_lines: [note('ana', 'ana-claude', '2026-12-17T17:30:00Z', long.trim())]}),
    entry(null, {closed: ['RS-ii8w0a9hcn2x'], session_lines: [{...note('lea', 'lea-code', '2026-12-17T08:00:00Z', 'Imported from the team’s handoff notes.'), imported: true, attribution: {member: null, agent: null, device: null, session: null, trust: 'imported', at: '2026-12-17T08:00:00Z'}}]}),
  ];
}

function reportOf(since: string, scenario: Scenario): StandupReport {
  // The project's zone is CET, one hour ahead of UTC in December.
  const day = new Date(Date.parse(since) + 3_600_000).toISOString().slice(0, 10);
  const titles = {...TITLES};
  // A day in the project's zone (CET) starts at 23:00 UTC the day before.
  const entries =
    scenario === 'empty'
      ? []
      : since.startsWith('2026-12-17T23:00')
        ? friday()
        : since.startsWith('2026-12-16T23:00')
          ? thursday(titles)
          : since.startsWith('2026-12-20T23:00')
            ? [entry('lea', {started: ['DOC-ii8w0c3fbyxa']})]
            : [];
  return {since: `${day}T00:00:00+01:00`, time_zone: 'Europe/Madrid', entries, titles};
}

/** The text `baton standup --markdown` writes: one heading per person, then each group's entries in the report's order. */
function markdownOf(report: StandupReport): string {
  const name = (id: string) => report.titles?.[id]?.title ?? id;
  const lines: string[] = [];
  for (const one of report.entries) {
    lines.push(`## ${one.member?.display_name ?? 'No person named'}`);
    for (const [word, ids] of [['Closed', one.closed], ['Started', one.started], ['Blocked', one.blocked], ['Results', one.results], ['Handoffs', one.handoffs]] as const) {
      for (const id of ids) lines.push(`- ${word}: ${name(id)}`);
    }
    for (const line of one.session_lines) lines.push(`- Notes: ${line.outcome.text}`);
    lines.push('');
  }
  return lines.join('\n');
}

const standupRoutes: RouteModule = ({path, method, url, response, json, problem, scenario}) => {
  if (method !== 'GET' || path !== '/v1/reports/standup') return false;
  const since = url.searchParams.get('since');
  if (!since) return (problem(422, 'validation'), true);
  const full = reportOf(since, scenario);
  const project = url.searchParams.get('project');
  const member = url.searchParams.get('member');
  const team = url.searchParams.get('team');
  // A team keeps its members' entries only; work with no person named belongs to no team.
  const inTeam = team ? new Set(teams.find((one) => one.id === team)?.members?.map((one) => one.member.id) ?? []) : null;
  const report: StandupReport = {
    ...full,
    entries: full.entries.filter((one) => (!project || one.project === project) && (!member || one.member?.id === member) && (!inTeam || (!!one.member && inTeam.has(one.member.id)))),
  };
  if (url.searchParams.get('format') === 'markdown') {
    response.writeHead(200, {'Content-Type': 'text/markdown; charset=utf-8', 'Cache-Control': 'no-store'});
    response.end(markdownOf(report));
    return true;
  }
  json(200, report);
  return true;
};

export default standupRoutes;
