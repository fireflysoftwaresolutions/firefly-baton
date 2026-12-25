// The trace graph of the fixture world at the one moment of world.ts: first what the EU fee report deliverable is built
// on (findings, an analysis, the dataset version it read and the pages they cite), then what the commit c3d4e5f came
// from and what checked and approved it. Test data only. Typed by the contract.
import type {Attribution, TraceEdge, TraceNode} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, ref} from '../world.ts';

const anaChain = (trust: Attribution['trust'], when: string): Attribution => ({
  member: ref('ana'),
  agent: {id: 'agt_claude_code_ClaudeCode', host_kind: 'claude-code', label: 'Claude Code'},
  device: {id: 'dev_ana_mbp', name: 'ana-mbp', kind: 'local', platform: 'macOS 15'},
  session: {id: 'ses_ana_cc', host_kind: 'claude-code', started_at: at(-44)},
  trust,
  at: when,
});

const node = (ref_: string, type: TraceNode['type'], label: string, extra: Partial<TraceNode> = {}): TraceNode => ({
  ref: ref_,
  type,
  label,
  state: null,
  attribution: null,
  unattributed: false,
  restricted: false,
  ...extra,
});

let edgeCounter = 0;
const edge = (from: string, relation: TraceEdge['relation'], to: string, minute: number): TraceEdge => ({
  id: `tre_${String(++edgeCounter).padStart(3, '0')}`,
  from,
  relation,
  to,
  depth: 1,
  created_at: at(-120 + minute),
});

export interface TraceGraph {
  readonly nodes: Map<string, TraceNode>;
  readonly edges: TraceEdge[];
  /** Nodes of another project: linked, but the reader may not see them. */
  readonly hidden: Set<string>;
  /** Start nodes in a project the reader cannot see (403). */
  readonly forbidden: Set<string>;
}

/** Ana's research agent and Ben's analysis agent, as their records name them. */
const connectorChain = (who: 'ana' | 'ben', label: string, when: string): Attribution => ({
  member: ref(who),
  agent: {id: `agt_${who}_${label.replace(/\W/g, '')}`, host_kind: who === 'ana' ? 'mcp:claude-ai' : 'codex', label},
  device: who === 'ana' ? {id: 'dev_claude_ai', name: 'claude.ai', kind: 'connector'} : {id: 'dev_ben_xps', name: 'ben-xps', kind: 'local', platform: 'Windows 11'},
  session: null,
  trust: who === 'ana' ? 'mcp_connector' : 'device_cli',
  at: when,
});

/** The graph for one reader; sessions of others that ended over 24 hours ago are restricted. */
export function buildTraceGraph(): TraceGraph {
  edgeCounter = 0;
  const nodes = [
    // EU fee launch: the deliverable and what it is built on.
    node('item:DLV-ii8vx3n5p7rs', 'item', 'EU fee report', {state: 'in_progress', attribution: {member: ref('lea'), agent: null, device: null, session: null, trust: 'console', at: at(-600)}}),
    node('finding:fnd_eu_fees_de', 'finding', 'DE fees, by Ana Ruiz · Claude', {state: 'source_changed', attribution: connectorChain('ana', 'Claude', at(-82))}),
    node('finding:fnd_eu_fees_fr', 'finding', 'FR fees, by Ana Ruiz · Claude', {state: 'source_missing', attribution: connectorChain('ana', 'Claude', at(-80))}),
    node('finding:fnd_eu_fees_nl', 'finding', 'NL fees, by Ana Ruiz · Claude', {state: 'passed', attribution: connectorChain('ana', 'Claude', at(-78))}),
    node('result:res_eu_volumes', 'result', 'Analysis EU fee volumes, by Ben Okafor · Codex', {state: 'input_changed', attribution: connectorChain('ben', 'Codex', at(-11))}),
    // The DE fees finding the benchmarks run recorded in its step 5 (worlds/runs.ts), traced from History's home.
    node('result:res_01jfb0q4z6x8n2m4k6h8g0f2de', 'result', 'DE fees, by Ana Ruiz · Claude Code', {state: 'recorded', attribution: anaChain('mcp_device', at(-82))}),
    node('dataset:sales.orders@12', 'dataset', 'sales.orders v12, 1,180,442 rows', {attribution: null}),
    node('dataset:sales.orders@13', 'dataset', 'sales.orders v13, today at 10:40', {attribution: null}),
    node('uri:example.org/eu-fees/de', 'uri', 'example.org/eu-fees/de, retrieved Dec 19'),
    node('commit:c3d4e5f', 'commit', 'c3d4e5f on feat/refunds', {state: 'approved', attribution: anaChain('git_hook', at(-71))}),
    node('session:ses_ana_cc', 'session', 'Claude Code on ana-mbp, Dec 21, 09:58', {state: 'active', attribution: anaChain('device_hook', at(-44))}),
    node('member:mbr_ana', 'member', 'Ana Ruiz'),
    node('activity:act_split', 'activity', 'Split the refund handler', {state: 'succeeded', attribution: anaChain('device_hook', at(-90))}),
    node('item:T-ihu5cyodam75', 'item', 'Refunds API', {state: 'in_progress'}),
    node('plan:P-ii8hmdz02jjq#R4.3', 'requirement', 'Refunds keep the original currency', {state: 'approved'}),
    node('plan:P-ii8hmdz02jjq', 'plan', 'Refunds redesign', {state: 'draft'}),
    node('plan:P-ii8hmdz02jjq@4', 'plan', 'Refunds redesign, version 4', {state: 'approved'}),
    node('plan:P-ihf0refunds', 'plan', 'Refunds, first spec', {state: 'superseded'}),
    node('check:chk_pytest', 'check', 'pytest packages/server · output digest 9f2c…e1a0', {state: 'passed', attribution: anaChain('device_hook', at(-72))}),
    node('approval:apr_c3d4e5f', 'approval', 'Lea Park, 10:38, against 2 checks', {
      state: 'approved',
      attribution: {member: ref('lea'), agent: null, device: {name: 'console', kind: 'web_console'}, session: null, trust: 'console', at: at(-4)},
    }),
    // An older commit of Ana's, from a session that ended three days ago: restricted for every reader.
    node('commit:a1b2c3d', 'commit', 'a1b2c3d on feat/refunds-prep', {state: 'passed', attribution: anaChain('git_hook', '2026-12-18T15:40:00Z')}),
    node('session:ses_ana_old', 'session', 'An older session of Ana Ruiz', {restricted: true}),
    // A commit made outside baton, and records from an import and from an outage.
    node('commit:9e8d7c6', 'commit', '9e8d7c6 on main', {state: 'recorded', unattributed: true}),
    node('item:T-ihf0imported', 'item', 'Currency table migration', {
      state: 'done',
      attribution: {member: ref('ben'), agent: null, device: null, session: null, trust: 'imported', at: '2026-12-21T08:00:00Z'},
    }),
    node('activity:act_replayed', 'activity', 'Fee rounding fix', {
      state: 'succeeded',
      attribution: {member: ref('ben'), agent: null, device: {id: 'dev_ben_xps', name: 'ben-xps', kind: 'local'}, session: null, trust: 'replayed', at: at(-200)},
    }),
  ];
  const edges = [
    edge('item:DLV-ii8vx3n5p7rs', 'used', 'finding:fnd_eu_fees_de', 0),
    edge('item:DLV-ii8vx3n5p7rs', 'used', 'finding:fnd_eu_fees_fr', 0),
    edge('item:DLV-ii8vx3n5p7rs', 'used', 'finding:fnd_eu_fees_nl', 0),
    edge('item:DLV-ii8vx3n5p7rs', 'used', 'result:res_eu_volumes', 0),
    edge('finding:fnd_eu_fees_de', 'baton:cites', 'uri:example.org/eu-fees/de', 0),
    edge('result:res_01jfb0q4z6x8n2m4k6h8g0f2de', 'baton:cites', 'uri:example.org/eu-fees/de', 0),
    edge('result:res_eu_volumes', 'used', 'dataset:sales.orders@12', 0),
    edge('dataset:sales.orders@13', 'wasDerivedFrom', 'dataset:sales.orders@12', 0),
    edge('commit:c3d4e5f', 'wasAssociatedWith', 'session:ses_ana_cc', 1),
    edge('session:ses_ana_cc', 'actedOnBehalfOf', 'member:mbr_ana', 2),
    edge('commit:c3d4e5f', 'wasGeneratedBy', 'activity:act_split', 3),
    edge('activity:act_split', 'wasAssociatedWith', 'session:ses_ana_cc', 4),
    edge('activity:act_split', 'baton:partOf', 'item:T-ihu5cyodam75', 5),
    edge('item:T-ihu5cyodam75', 'baton:implements', 'plan:P-ii8hmdz02jjq#R4.3', 6),
    edge('commit:c3d4e5f', 'baton:checks', 'check:chk_pytest', 7),
    edge('commit:c3d4e5f', 'baton:approves', 'approval:apr_c3d4e5f', 8),
    // Three links beyond the third: the requirement's plan, its approved version and the spec it replaces.
    edge('plan:P-ii8hmdz02jjq#R4.3', 'baton:partOf', 'plan:P-ii8hmdz02jjq', 9),
    edge('plan:P-ii8hmdz02jjq', 'wasDerivedFrom', 'plan:P-ii8hmdz02jjq@4', 10),
    edge('plan:P-ii8hmdz02jjq@4', 'wasDerivedFrom', 'plan:P-ihf0refunds', 11),
    // The older commit and its restricted session, which still leads on to the item.
    edge('commit:a1b2c3d', 'wasAssociatedWith', 'session:ses_ana_old', 12),
    edge('session:ses_ana_old', 'actedOnBehalfOf', 'member:mbr_ana', 13),
    edge('commit:a1b2c3d', 'baton:partOf', 'item:T-ihu5cyodam75', 14),
    edge('item:T-ihu5cyodam75', 'baton:partOf', 'item:T-ihf0imported', 15),
    edge('activity:act_split', 'wasInformedBy', 'activity:act_replayed', 16),
    // A link into the Ledger project, which the reader may not see.
    edge('item:T-ihu5cyodam75', 'used', 'item:T-ledger0rounding', 17),
  ];
  return {
    nodes: new Map(nodes.map((one) => [one.ref, one])),
    edges,
    hidden: new Set(['item:T-ledger0rounding']),
    forbidden: new Set(['commit:0ff1ce5']),
  };
}
