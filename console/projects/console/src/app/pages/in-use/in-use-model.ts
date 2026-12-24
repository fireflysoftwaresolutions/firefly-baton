import {
  absoluteTime,
  count,
  documentName,
  firstName,
  globMatch,
  listOf,
  modeIcon,
  modeWord,
  ordinal,
  pillMode,
  possessive,
  resourceWords,
  type Claim,
  type ClaimsMapClaim,
  type ClaimsMapNode,
  type IconName,
  type PartNode,
  type PillMode,
  type Source,
} from 'baton-ui';

/** In use's two views: All parts, and Needs attention, the parts someone waits for and the parts of stuck claims. */
export type ShowFilter = 'all' | 'attention';

/** One card of the claims map: a source the project binds, or the parts no source names. */
export interface SourceCard {
  readonly id: string;
  /** As a person knows it: "Pricing", "acme-analytics"; a repository by its key, "acme/fee-engine". */
  readonly name: string;
  readonly key: boolean;
  readonly icon: IconName;
  /** Its kind in words: "SharePoint library; edits in other apps are not stopped", "Research corpus, version 3". */
  readonly meta: string;
  /** A repository or a folder: its parts are the paths the claims map reads for it. */
  readonly paths: boolean;
}

const PROVIDERS: Partial<Record<NonNullable<Source['provider']>, string>> = {
  sharepoint: 'SharePoint library',
  onedrive: 'OneDrive library',
  google_drive: 'Google Drive folder',
  confluence: 'Confluence space',
  notion: 'Notion workspace',
  bigquery: 'BigQuery dataset',
  postgresql: 'PostgreSQL database',
  snowflake: 'Snowflake database',
  s3: 'S3 bucket',
  gcs: 'Cloud Storage bucket',
  azure_blob: 'Azure Blob container',
};

const SOURCE_ICONS: Record<Source['kind'], IconName> = {
  documents: 'library-big',
  corpus: 'book-marked',
  dataset: 'database',
  folder: 'folder-sync',
  git: 'folder-git-2',
  uri: 'link',
};

const PATH_KINDS = new Set<Source['kind']>(['git', 'folder']);

/** "github.com/acme/fee-engine" → "acme/fee-engine". */
function repositoryKey(url: string): string {
  return url.replace(/^[a-z]+:\/\//, '').replace(/^[^/]+\.[a-z]+\//, '').replace(/\.git$/, '');
}

function repositoryKind(url: string): string {
  const host = url.replace(/^[a-z]+:\/\//, '').split('/')[0];
  if (host.endsWith('github.com')) return 'GitHub repository';
  if (host.includes('gitlab')) return 'GitLab repository';
  if (host.includes('bitbucket')) return 'Bitbucket repository';
  return 'Repository';
}

/** The card of a bound source. */
export function cardOf(source: Source): SourceCard {
  const base = {id: source.id, icon: SOURCE_ICONS[source.kind] ?? 'link', paths: PATH_KINDS.has(source.kind)};
  switch (source.kind) {
    case 'git':
      return {...base, name: repositoryKey(source.display_url), key: true, meta: repositoryKind(source.normalized_url)};
    case 'documents':
      return {...base, name: source.display_url, key: false, meta: `${(source.provider && PROVIDERS[source.provider]) ?? 'Document library'}; edits in other apps are not stopped`};
    case 'corpus':
      return {...base, name: source.display_url, key: false, meta: source.corpus_version ? `Research corpus, version ${source.corpus_version}` : 'Research corpus'};
    case 'dataset':
      return {...base, name: source.display_url, key: false, meta: (source.provider && PROVIDERS[source.provider]) ?? 'Dataset'};
    case 'folder':
      return {...base, name: source.display_url, key: false, meta: 'Folder; edits in other apps are not stopped'};
    default:
      return {...base, name: source.display_url, key: false, meta: 'Web address'};
  }
}

/** The cards for what no bound source names, in the order they follow the sources. */
export const OTHER_CARDS: readonly SourceCard[] = [
  {id: 'other:documents', name: 'Other documents', key: false, icon: 'file-type', meta: 'Documents outside this project’s sources; edits in other apps are not stopped', paths: false},
  {id: 'other:data', name: 'Other datasets', key: false, icon: 'database', meta: 'Datasets outside this project’s sources', paths: false},
  {id: 'other:named', name: 'Questions, topics and deliverables', key: false, icon: 'circle-question-mark', meta: 'Named parts of the work', paths: false},
  {id: 'other:paths', name: 'Other paths', key: false, icon: 'folder-tree', meta: 'Paths in sources outside this project’s own', paths: false},
  {id: 'other:work', name: 'Work items and activities', key: false, icon: 'list-checks', meta: 'Locks on work items and activities', paths: false},
];

const address = (text: string) => text.toLowerCase().replace(/^[a-z]+:\/\//, '');

/** The card a claimed resource belongs to: its source, or one of the cards for what no source names. */
export function homeOf(resource: Claim['resource'], sources: readonly Source[]): string {
  const ofKind = (kind: Source['kind']) => sources.filter((one) => one.kind === kind);
  switch (resource.kind) {
    case 'path': {
      const paths = sources.filter((one) => PATH_KINDS.has(one.kind));
      const named = resource.source;
      const found = named ? paths.find((one) => named === one.id || named === one.normalized_url || named === one.display_url) : paths.length === 1 ? paths[0] : undefined;
      return found?.id ?? 'other:paths';
    }
    case 'doc':
    case 'doc_part': {
      const documents = ofKind('documents');
      const uri = resource.uri ? address(resource.uri) : '';
      const found = uri ? documents.find((one) => uri.startsWith(address(one.normalized_url))) : documents.length === 1 ? documents[0] : undefined;
      return found?.id ?? 'other:documents';
    }
    case 'dataset': {
      const datasets = ofKind('dataset');
      const name = resource.dataset ? `${resource.dataset.namespace}.${resource.dataset.name}` : '';
      const found = datasets.find((one) => !!name && (one.normalized_url.endsWith(name) || one.display_url === name)) ?? (datasets.length === 1 ? datasets[0] : undefined);
      return found?.id ?? 'other:data';
    }
    case 'named': {
      const kind = (resource.named ?? '').split(':')[0];
      const corpora = ofKind('corpus');
      return (kind === 'question' || kind === 'topic') && corpora.length === 1 ? corpora[0].id : 'other:named';
    }
    default:
      return 'other:work';
  }
}

/** One part of a source before the tree is filtered: a document, a section, a table, a question, a path. */
export interface Part {
  readonly id: string;
  readonly name: string;
  /** The file a part belongs to: "EU fee report.docx" for its section "2 Market size". */
  readonly within?: string | null;
  /** A path part's whole path in its source, which Find a part matches too: "src/fees/caps" for the row "caps/". */
  readonly path?: string | null;
  /** The name screen readers and voice control hear: the visible text, then the kind, "EU fee report.docx › 2 Market size, section". */
  readonly spoken?: string | null;
  readonly key: boolean;
  readonly icon: IconName | null;
  readonly tag?: string | null;
  /** What it is, after its name in its accessible description: "section of EU fee report.docx", "folder". */
  readonly phrase: string;
  readonly claims: readonly Claim[];
  /** Loaded parts under it; undefined while a folder's children are not loaded yet. */
  readonly children?: readonly Part[];
  /** How many parts the source says it has under it, loaded or not. */
  readonly childCount: number;
  /** The latest edit the claims map saw on it: when, and by whom when known. */
  readonly touched?: {readonly at: string; readonly by: string | null} | null;
  /** A path the project's policy says something about: "Exempt: never claimed automatically". */
  readonly note?: string | null;
}

const byName = (a: Part, b: Part) => a.name.localeCompare(b.name, 'en', {numeric: true});

/**
 * The parts in use of a source built from its claims, flat, one row each (console.md, In use): each document and its
 * sections as file › part, each dataset and its partitions, then questions, topics and the rest by name.
 */
/**
 * The parts in use on one card, from its claims. `titles` names the work items the reader can read (id → title), so a
 * work item lock reads as its item, its id as a tag; one the page could not read keeps its id.
 */
export function partsFromClaims(cardId: string, claims: readonly Claim[], titles: ReadonlyMap<string, string> = new Map()): Part[] {
  const documents = new Map<string, {own: Claim[]; parts: Map<string, Claim[]>; deck: boolean}>();
  const datasets = new Map<string, {own: Claim[]; parts: Map<string, Claim[]>}>();
  /** Named parts by their raw name ("question:eu-fees-de"), so a part's id and its link stay the same as its words change. */
  const singles = new Map<string, {claims: Claim[]; words: ReturnType<typeof resourceWords>}>();
  const push = <K>(map: Map<K, Claim[]>, key: K, claim: Claim) => map.set(key, [...(map.get(key) ?? []), claim]);
  for (const claim of claims) {
    const resource = claim.resource;
    if (resource.kind === 'doc' || resource.kind === 'doc_part') {
      const name = documentName(resource);
      const entry = documents.get(name) ?? {own: [], parts: new Map<string, Claim[]>(), deck: /\.(pptx?|key|odp)$/i.test(name)};
      documents.set(name, entry);
      if (resource.kind === 'doc') entry.own.push(claim);
      else push(entry.parts, resourceWords(resource, claim.source).label, claim);
    } else if (resource.kind === 'dataset' && resource.dataset) {
      const name = `${resource.dataset.namespace}.${resource.dataset.name}`;
      const entry = datasets.get(name) ?? {own: [], parts: new Map<string, Claim[]>()};
      datasets.set(name, entry);
      const partition = (resource.dataset.partition ?? []).map((part) => `${part.key}=${part.value}`).join('/');
      if (partition) push(entry.parts, partition, claim);
      else entry.own.push(claim);
    } else {
      const words = resourceWords(resource, claim.source);
      const raw = resource.kind === 'named' && resource.named ? resource.named : words.label;
      const entry = singles.get(raw) ?? {claims: [], words};
      entry.claims.push(claim);
      singles.set(raw, entry);
    }
  }
  const parts: Part[] = [];
  for (const [name, entry] of [...documents].sort(([a], [b]) => a.localeCompare(b))) {
    const id = `${cardId}:doc:${name}`;
    if (entry.own.length) parts.push({id, name, key: false, icon: entry.deck ? 'presentation' : 'file-type', phrase: entry.deck ? 'presentation' : 'document', claims: entry.own, childCount: 0});
    const sections = [...entry.parts]
      .map(([label, on]): Part => ({id: `${id}#${label}`, name: label, within: name, spoken: `${name} › ${label}, section`, key: false, icon: entry.deck ? 'presentation' : 'file-type', phrase: `section of ${name}`, claims: on, childCount: 0}))
      .sort(byName);
    parts.push(...sections);
  }
  for (const [name, entry] of [...datasets].sort(([a], [b]) => a.localeCompare(b))) {
    const id = `${cardId}:data:${name}`;
    if (entry.own.length) parts.push({id, name: `Dataset: ${name}`, key: false, icon: 'sheet', phrase: 'table', claims: entry.own, childCount: 0});
    const partitions = [...entry.parts]
      .map(([label, on]): Part => ({id: `${id}#${label}`, name: label, within: name, spoken: `${name} › ${label}, partition`, key: true, icon: 'sheet', phrase: `partition of ${name}`, claims: on, childCount: 0}))
      .sort(byName);
    parts.push(...partitions);
  }
  for (const [raw, entry] of [...singles].sort(([a], [b]) => a.localeCompare(b))) {
    const title = entry.claims[0].resource.kind === 'item' ? titles.get(raw) : undefined;
    if (title) {
      parts.push({id: `${cardId}:named:${raw}`, name: title, tag: raw, spoken: `${title}, work item`, key: false, icon: entry.words.icon, phrase: entry.words.phrase, claims: entry.claims, childCount: 0});
    } else {
      parts.push({id: `${cardId}:named:${raw}`, name: entry.words.label, key: entry.words.key, icon: entry.words.icon, phrase: entry.words.phrase, claims: entry.claims, childCount: 0});
    }
  }
  return parts;
}

/** One path of the claims map, with the full claims that sit on it (joined from GET /v1/claims by id). */
export interface MapEntry {
  readonly path: string;
  readonly kind: ClaimsMapNode['kind'];
  readonly claims: readonly Claim[];
  readonly touchedAt: string | null;
  readonly touchedBy: string | null;
  /** How many children the server says the path has, loaded or not. */
  readonly childCount: number;
}

const segments = (path: string) => path.split('/').filter(Boolean);

/** A pattern sits under its deepest literal directory; a path under its directory. */
export function parentOf(path: string, kind: ClaimsMapNode['kind']): string {
  const parts = segments(path);
  if (kind === 'pattern') {
    const literal: string[] = [];
    for (const part of parts) {
      if (/[*?[\]{}]/.test(part)) break;
      literal.push(part);
    }
    return literal.join('/');
  }
  return parts.slice(0, -1).join('/');
}

/** What a path is called in its row: "api/", "users.py", or a pattern relative to its directory. */
export function nodeName(path: string, kind: ClaimsMapNode['kind']): string {
  if (kind === 'pattern') {
    const parent = parentOf(path, kind);
    return parent ? path.slice(parent.length + 1) : path;
  }
  const last = segments(path).at(-1) ?? path;
  return kind === 'dir' ? `${last}/` : last;
}

/** The map's flat paths, keyed by path, each with its full claims; summaries without a full claim are skipped. */
export function entriesOf(nodes: readonly ClaimsMapNode[], claims: ReadonlyMap<string, Claim>): Map<string, MapEntry> {
  const entries = new Map<string, MapEntry>();
  for (const node of nodes) {
    entries.set(node.path, {
      path: node.path,
      kind: node.kind,
      claims: node.claims.map((summary) => claims.get(summary.claim)).filter((claim): claim is Claim => !!claim),
      touchedAt: node.recently_touched_at ?? null,
      touchedBy: node.recently_touched_by?.member?.display_name ?? null,
      childCount: node.children,
    });
  }
  return entries;
}

/** The claim ids of the map (its nodes' and the claims over its root) that are not in the claims list, to read one by one. */
export function missingClaims(nodes: readonly ClaimsMapNode[], claims: ReadonlyMap<string, Claim>, root: readonly ClaimsMapClaim[] = []): string[] {
  const ids = [...nodes.flatMap((node) => node.claims.map((summary) => summary.claim)), ...root.map((summary) => summary.claim)];
  return [...new Set(ids.filter((id) => !claims.has(id)))].sort();
}

/** The full claims of the map's claims over its root (D188), in their order; those not read yet are skipped. */
export function rootClaimsOf(root: readonly ClaimsMapClaim[] | undefined, claims: ReadonlyMap<string, Claim>): Claim[] {
  return (root ?? []).map((summary) => claims.get(summary.claim)).filter((claim): claim is Claim => !!claim);
}

const order: Record<ClaimsMapNode['kind'], number> = {dir: 0, file: 1, pattern: 2};
const PATH_PHRASE: Record<ClaimsMapNode['kind'], string> = {dir: 'folder', file: 'file', pattern: 'pattern'};

/**
 * The parts of a repository or a folder: folders first, then files, then patterns, each by name. The claims over the
 * whole source, which no path shows (`root_claims`, D188), come first as one part, "All of acme/fee-engine".
 */
export function partsFromPaths(cardId: string, entries: ReadonlyMap<string, MapEntry>, noteOf: (path: string) => string | null, root: readonly Claim[] = [], sourceName = 'the source'): Part[] {
  const children = new Map<string, MapEntry[]>();
  for (const entry of entries.values()) {
    const parent = parentOf(entry.path, entry.kind);
    children.set(parent, [...(children.get(parent) ?? []), entry]);
  }
  for (const list of children.values()) list.sort((a, b) => order[a.kind] - order[b.kind] || a.path.localeCompare(b.path));
  const make = (entry: MapEntry): Part => {
    const loaded = children.get(entry.path) ?? [];
    const folder = entry.kind !== 'file';
    return {
      id: `${cardId}:${entry.path}`,
      name: nodeName(entry.path, entry.kind),
      path: entry.path,
      key: true,
      icon: entry.kind === 'pattern' ? 'list-filter' : null,
      tag: entry.kind === 'pattern' ? 'pattern' : null,
      phrase: PATH_PHRASE[entry.kind],
      claims: entry.claims,
      children: folder && (loaded.length || entry.childCount === 0) ? loaded.map(make) : folder ? undefined : [],
      childCount: Math.max(entry.childCount, loaded.length),
      touched: entry.touchedAt ? {at: entry.touchedAt, by: entry.touchedBy} : null,
      note: noteOf(entry.path),
    };
  };
  const whole: Part[] = root.length ? [{id: `${cardId}:`, name: `All of ${sourceName}`, key: false, icon: 'folder-tree', phrase: 'the whole source', claims: root, childCount: 0}] : [];
  return [...whole, ...(children.get('') ?? []).map(make)];
}

/** A holder's or a waiter's pill on a part's row. */
export interface Pill {
  readonly mode: PillMode;
  readonly icon: IconName;
  /** "Lea Park", "Ana Ruiz, intent", "Ben Okafor, parked", "Ben and Lea", "Ben waits". */
  readonly label: string;
  readonly claim: Claim;
}

const holderName = (claim: Claim) => claim.holder.member?.display_name ?? 'A former member';

/** The pills of a part: one per claimed resource with its holders, then each waiter in queue order. */
export function pillsOf(claims: readonly Claim[]): Pill[] {
  const held = claims.filter((claim) => claim.state === 'granted');
  const pills: Pill[] = [];
  for (const key of [...new Set(held.map((claim) => claim.resource_key))]) {
    const holders = held.filter((claim) => claim.resource_key === key);
    const first = holders[0];
    const mode = pillMode(first);
    const names = holders.map(holderName);
    let label = names.length === 1 ? names[0] : names.length === 2 ? listOf(names.map(firstName)) : count(names.length, 'holder');
    if (mode === 'intent') label += ', intent';
    if (mode === 'parked') label += ', parked';
    pills.push({mode, icon: modeIcon(mode), label, claim: first});
  }
  const waiting = claims.filter((claim) => claim.state === 'waiting').sort((a, b) => (a.queue_position ?? 0) - (b.queue_position ?? 0) || a.id.localeCompare(b.id));
  for (const claim of waiting) pills.push({mode: 'waiting', icon: modeIcon('waiting'), label: `${firstName(holderName(claim))} waits`, claim});
  return pills;
}

/** What a part's row shows besides its name. */
export interface PartRow {
  readonly claims: readonly Claim[];
  readonly pills: readonly Pill[];
  /** When nothing is claimed on the part itself: "2 claims below", "Not claimed", the policy's word. */
  readonly note: string | null;
  /** Its last change: "10:41, Lea Park". */
  readonly changed: string | null;
  /** A stale holder's claim: "lapses at 10:43". */
  readonly lapses: string | null;
  /** The claim the part opens: the one held there, or the first waiter's. */
  readonly opens: Claim | null;
}

export interface CardTree {
  readonly nodes: PartNode[];
  readonly rows: ReadonlyMap<string, PartRow>;
  /** Parts to open: with claims under them, or, while filtering, with matches under them. */
  readonly open: ReadonlySet<string>;
  /** The parts that match the filters, in tree order (for Enter in Find a part). */
  readonly matchOrder: readonly string[];
}

/**
 * A claim whose holder's session stopped sending heartbeats, so it lapses by itself unless someone acts (D669). Never
 * one a handoff carries, which follows the handoff, nor a parked one, which waits for its owner's next session.
 */
export function isStuck(claim: Claim): boolean {
  return claim.state === 'granted' && !claim.carried_by && claim.lease_class !== 'parked' && claim.holder.session?.state === 'stale' && !!claim.lease_end;
}

/** What Needs attention lists (D669): a part someone waits for, or, now only, a part a stuck claim holds. */
const needsAttention = (part: Part, past: boolean) => part.claims.some((claim) => claim.state === 'waiting' || (!past && isStuck(claim)));

/** The latest change of a part: its last edit, or the last time one of its claims was granted or asked for. */
function lastChange(part: Part): {at: number; text: string | null; by: string | null} | null {
  const moments: {at: number; by: string | null}[] = [];
  if (part.touched) moments.push({at: Date.parse(part.touched.at), by: part.touched.by});
  for (const claim of part.claims) {
    const at = claim.state === 'waiting' ? claim.requested_at : claim.granted_at;
    if (at) moments.push({at: Date.parse(at), by: claim.holder.member?.display_name ?? null});
  }
  for (const child of part.children ?? []) {
    const latest = lastChange(child);
    if (latest) moments.push({at: latest.at, by: latest.by});
  }
  if (!moments.length) return null;
  const latest = moments.reduce((a, b) => (b.at > a.at ? b : a));
  return {...latest, text: null};
}

function claimWords(pill: Pill, now: Date, zone: string, past: boolean): string {
  const claim = pill.claim;
  if (pill.mode === 'waiting') return `${holderName(claim)} waits${claim.queue_position ? `, ${ordinal(claim.queue_position)}` : ''}`;
  const words = [modeWord(pill.mode)];
  if (claim.enforcement === 'advisory') words.push('advisory');
  words.push(pill.label.replace(/, (intent|parked)$/, ''));
  if (!past && claim.lease_end) words.push(`until ${absoluteTime(new Date(claim.lease_end.at), now, zone)}`);
  return words.join(', ');
}

/**
 * A source's parts as the tree draws them. With a filter (Needs attention, or words in Find a part) only matching
 * parts and the parts above them stay, and those open; otherwise the parts with claims under them open.
 */
export function cardTree(parts: readonly Part[], show: ShowFilter, find: string, now: Date, zone: string, past: boolean): CardTree {
  const words = find.trim().toLowerCase();
  const filtering = show !== 'all' || !!words;
  const rows = new Map<string, PartRow>();
  const open = new Set<string>();
  const matchOrder: string[] = [];
  const matches = (part: Part) =>
    (show !== 'attention' || needsAttention(part, past)) && (!words || `${part.within ?? ''} ${part.name}`.toLowerCase().includes(words) || !!part.path?.toLowerCase().includes(words));
  const anyBelow = (part: Part): boolean => (part.children ?? []).some((child) => child.claims.length > 0 || anyBelow(child));
  const claimedBelow = (part: Part): number => (part.children ?? []).reduce((sum, child) => sum + new Set(child.claims.filter((claim) => claim.state === 'granted').map((claim) => claim.resource_key)).size + claimedBelow(child), 0);

  const visit = (part: Part): PartNode | null => {
    const kept = (part.children ?? []).map(visit).filter((node): node is PartNode => !!node);
    const self = matches(part);
    if (filtering && !self && !kept.length) return null;
    if (self && filtering) matchOrder.push(part.id);
    const below = claimedBelow(part);
    if (filtering ? kept.length > 0 : anyBelow(part)) open.add(part.id);
    const pills = pillsOf(part.claims);
    const latest = lastChange(part);
    const changed = latest ? `${absoluteTime(new Date(latest.at), now, zone)}${latest.by ? `, ${latest.by}` : ''}` : null;
    const stale = part.claims.find(isStuck);
    const lapses = !past && stale ? `lapses at ${absoluteTime(new Date(stale.lease_end!.at), now, zone)}` : null;
    const note = pills.length ? null : below > 0 ? `${count(below, 'claim')} below` : (part.note ?? 'Not claimed');
    const opens = part.claims.find((claim) => claim.state === 'granted') ?? part.claims[0] ?? null;
    rows.set(part.id, {claims: part.claims, pills, note, changed, lapses, opens});
    const said = pills.length ? `${part.phrase}: ${pills.map((pill) => claimWords(pill, now, zone, past)).join('; ')}` : `${part.phrase}, ${note!.toLowerCase()}`;
    const description = `${said}${lapses ? `, ${lapses}` : ''}${changed ? `. Last change ${changed}` : ''}`;
    const loaded = part.children;
    const hasChildren = part.childCount > 0 || (loaded?.length ?? 0) > 0;
    return {
      id: part.id,
      name: part.name,
      within: part.within ?? null,
      spoken: part.spoken ?? null,
      key: part.key,
      icon: part.icon,
      tag: part.tag ?? null,
      hasChildren: filtering ? kept.length > 0 : hasChildren,
      children: loaded === undefined && !filtering ? undefined : kept,
      more: !filtering && loaded && loaded.length && part.childCount > loaded.length ? part.childCount - loaded.length : undefined,
      description,
    };
  };
  const nodes = parts.map(visit).filter((node): node is PartNode => !!node);
  return {nodes, rows, open, matchOrder};
}

/** The claims of every card, in the order of the cards: the sources as bound, then the cards for the rest. */
export function placeClaims(claims: readonly Claim[], sources: readonly Source[]): Map<string, Claim[]> {
  const placed = new Map<string, Claim[]>();
  for (const claim of claims) {
    const home = homeOf(claim.resource, sources);
    placed.set(home, [...(placed.get(home) ?? []), claim]);
  }
  return placed;
}

/** "Ben Okafor waits for 3 Fees by country" for each waiting request, in queue order. */
function waits(claims: readonly Claim[]): string[] {
  return claims
    .filter((claim) => claim.state === 'waiting')
    .sort((a, b) => (a.queue_position ?? 0) - (b.queue_position ?? 0) || a.id.localeCompare(b.id))
    .map((claim) => `${firstName(claim.holder.member?.display_name ?? 'Someone')} waits for ${resourceWords(claim.resource, claim.source).label}`);
}

/** "Cara’s claim lapses at 10:43" for each stuck claim, the first to lapse first: the tree's row names its part (D931). */
function stuck(claims: readonly Claim[], now: Date, zone: string): string[] {
  return claims
    .filter(isStuck)
    .sort((a, b) => a.lease_end!.at.localeCompare(b.lease_end!.at) || a.id.localeCompare(b.id))
    .map((claim) => `${possessive(firstName(claim.holder.member?.display_name ?? 'Someone'))} claim lapses at ${absoluteTime(new Date(claim.lease_end!.at), now, zone)}`);
}

/**
 * In use's context line puts what needs the reader first (D669, D695, D928): now (with `lapse`, never at a past
 * moment) the stuck claim that lapses first, by its holder and its time, then the first wait, "Cara’s claim lapses at
 * 10:43; Ben waits for 3 Fees by country". The count, which the tab's badge gives, shows only when the line names
 * neither, "6 things in use in 4 sources; nobody waits", so the lapse time stays whole beside an open sheet. A claimed
 * resource counts once, with all its holders; waiting requests are not in use yet. Parked claims say whose next
 * session adopts them.
 */
export function mapAnswer(claims: readonly Claim[], cards: readonly SourceCard[], sources: readonly Source[], project: string, lapse: {readonly now: Date; readonly zone: string} | null = null): string {
  const byResource = new Map<string, Claim>();
  for (const claim of claims) if (claim.state === 'granted' && !byResource.has(claim.resource_key)) byResource.set(claim.resource_key, claim);
  const listed = [...byResource.values()];
  if (!listed.length) return `Nothing is in use in ${project} right now`;
  const homes = new Set(listed.map((claim) => homeOf(claim.resource, sources)));
  const named = [...cards, ...OTHER_CARDS].filter((card) => homes.has(card.id));
  const head = `${count(listed.length, 'thing')} in use in ${named.length === 1 ? named[0].name : count(homes.size, 'source')}`;
  // Parked claims keep their sentence after the rest: the stuck claim and the first wait still come first (D669).
  const parked = listed.filter((claim) => claim.lease_class === 'parked');
  const owners = [...new Set(parked.map((claim) => claim.holder.member?.display_name ?? 'someone'))];
  const parkedLine = parked.length
    ? [`${parked.length === 1 ? '1 is' : `${parked.length} are`} parked for ${owners.length === 1 ? owners[0] : `${owners.length} people`} until ${owners.length === 1 ? 'their next session' : 'their next sessions'}`]
    : [];
  const waiting = waits(claims.filter((claim) => claim.state === 'granted' || claim.state === 'waiting'));
  const lapsing = lapse ? stuck(listed, lapse.now, lapse.zone) : [];
  const first = lapsing.length ? [`${lapsing[0]}${lapsing.length > 1 ? `, and ${lapsing.length - 1} more ${lapsing.length === 2 ? 'lapses' : 'lapse'}` : ''}`] : [];
  const more = waiting.length > 1 ? `, and ${waiting.length - 1} more ${waiting.length === 2 ? 'waits' : 'wait'}` : '';
  const needs = [...first, ...(waiting.length ? [`${waiting[0]}${more}`] : [])];
  return [...(needs.length ? needs : [head, 'nobody waits']), ...parkedLine].join('; ');
}

/**
 * Whether a claim pattern of the policy (exempt or shared by default) covers a path: literal, `*` within a folder and
 * `**` across folders; a pattern without a slash also covers that name in any folder.
 */
export function patternCovers(pattern: string, path: string): boolean {
  if (globMatch(pattern, path)) return true;
  if (pattern.includes('/')) return false;
  for (let index = path.indexOf('/'); index !== -1; index = path.indexOf('/', index + 1)) {
    if (globMatch(pattern, path.slice(index + 1))) return true;
  }
  return false;
}

/** The policy's word on a path: "Exempt: never claimed automatically" or "Shared by default", or null. */
export function policyNote(path: string, exempt: readonly string[], shared: readonly string[]): string | null {
  if (exempt.some((pattern) => patternCovers(pattern, path))) return 'Exempt: never claimed automatically';
  if (shared.some((pattern) => patternCovers(pattern, path))) return 'Shared by default';
  return null;
}

/** Directories with claims below them: open at first, so every claim shows. */
export function openForClaims(entries: ReadonlyMap<string, MapEntry>): Set<string> {
  const open = new Set<string>();
  for (const entry of entries.values()) {
    if (!entry.claims.length) continue;
    let parent = parentOf(entry.path, entry.kind);
    while (parent) {
      open.add(parent);
      parent = parentOf(parent, 'dir');
    }
  }
  return open;
}
