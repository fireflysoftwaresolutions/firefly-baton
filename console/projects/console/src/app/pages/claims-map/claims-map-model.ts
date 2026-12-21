import {
  absoluteTime,
  claimPattern,
  count,
  firstName,
  globMatch,
  listOf,
  type Claim,
  type ClaimsMapNode,
  type FileTreeNode,
} from 'baton-ui';

export type ShowFilter = 'all' | 'claimed' | 'waiting';

/** One path of the map, with the full claims that sit on it (joined from GET /v1/claims by id). */
export interface MapEntry {
  readonly path: string;
  readonly kind: ClaimsMapNode['kind'];
  readonly claims: readonly Claim[];
  readonly touchedAt: string | null;
  /** How many children the server says the path has, loaded or not. */
  readonly childCount: number;
}

/** What the tree row shows after a node's name, by node id. */
export interface RowInfo {
  readonly entry: MapEntry;
  /** Claims on this path, then the number of claims below it while it is collapsed. */
  readonly below: number;
  /** For each claim of the row, the label of its baton: the holder when the pattern is the path itself. */
  readonly labels: ReadonlyMap<string, string | undefined>;
  readonly holders: ReadonlyMap<string, number>;
  /** One baton per claimed resource: a shared claim with several holders shows once. */
  readonly bars: readonly Claim[];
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

/** What a node is called in its row: "api/", "users.py", or a pattern relative to its directory. */
export function nodeName(path: string, kind: ClaimsMapNode['kind']): string {
  if (kind === 'pattern') {
    const parent = parentOf(path, kind);
    return parent ? path.slice(parent.length + 1) : path;
  }
  const last = segments(path).at(-1) ?? path;
  return kind === 'dir' ? `${last}/` : last;
}

/** The map's flat nodes, keyed by path, each with its full claims; summaries without a full claim are skipped. */
export function entriesOf(nodes: readonly ClaimsMapNode[], claims: ReadonlyMap<string, Claim>): Map<string, MapEntry> {
  const entries = new Map<string, MapEntry>();
  for (const node of nodes) {
    entries.set(node.path, {
      path: node.path,
      kind: node.kind,
      claims: node.claims.map((summary) => claims.get(summary.claim)).filter((claim): claim is Claim => !!claim),
      touchedAt: node.recently_touched_at ?? null,
      childCount: node.children,
    });
  }
  return entries;
}

/** The claim ids of the map that are not in the claims list, to read one by one. */
export function missingClaims(nodes: readonly ClaimsMapNode[], claims: ReadonlyMap<string, Claim>): string[] {
  return [...new Set(nodes.flatMap((node) => node.claims.map((summary) => summary.claim)).filter((id) => !claims.has(id)))].sort();
}

const order: Record<ClaimsMapNode['kind'], number> = {dir: 0, file: 1, pattern: 2};

function matches(entry: MapEntry, show: ShowFilter, find: string): boolean {
  const claimed = entry.claims.length > 0;
  const waited = entry.claims.some((claim) => claim.state === 'waiting' || claim.queue_length > 0);
  if (show === 'claimed' && !claimed) return false;
  if (show === 'waiting' && !waited) return false;
  return !find || entry.path.toLowerCase().includes(find);
}

export interface BuiltTree {
  readonly roots: FileTreeNode[];
  /** Directories the filters open, so their matches show. */
  readonly openForMatches: ReadonlySet<string>;
  /** The paths that match the filters, in tree order (for Enter in Find a path). */
  readonly matchOrder: readonly string[];
  readonly rows: ReadonlyMap<string, RowInfo>;
}

/**
 * The tree of the claims map: directories first, then files, then patterns, each by name. With a filter (Show or
 * Find a path) only matching paths and their directories stay, and those directories open.
 */
export function buildTree(entries: ReadonlyMap<string, MapEntry>, root: string, show: ShowFilter, find: string, describe: (row: RowInfo) => string): BuiltTree {
  const words = find.trim().toLowerCase();
  const filtering = show !== 'all' || !!words;
  const children = new Map<string, MapEntry[]>();
  for (const entry of entries.values()) {
    const parent = parentOf(entry.path, entry.kind);
    children.set(parent, [...(children.get(parent) ?? []), entry]);
  }
  for (const list of children.values()) list.sort((a, b) => order[a.kind] - order[b.kind] || a.path.localeCompare(b.path));

  const keep = new Set<string>();
  const openForMatches = new Set<string>();
  const matchOrder: string[] = [];
  const visit = (path: string): boolean => {
    let anyBelow = false;
    for (const entry of children.get(path) ?? []) {
      const below = visit(entry.path);
      const self = matches(entry, show, words);
      if (self) matchOrder.push(entry.path);
      if (self || below) {
        keep.add(entry.path);
        anyBelow = true;
        if (below && filtering) openForMatches.add(entry.path);
      }
    }
    return anyBelow;
  };
  visit(root);

  const rows = new Map<string, RowInfo>();
  const claimsBelow = (path: string): number =>
    (children.get(path) ?? []).reduce((sum, entry) => sum + entry.claims.length + claimsBelow(entry.path), 0);
  const make = (entry: MapEntry): FileTreeNode => {
    const loaded = (children.get(entry.path) ?? []).filter((child) => !filtering || keep.has(child.path));
    const allLoaded = (children.get(entry.path) ?? []).length;
    const holders = new Map<string, number>();
    for (const claim of entry.claims) if (claim.mode === 'shared') holders.set(claim.resource_key, (holders.get(claim.resource_key) ?? 0) + 1);
    const labels = new Map<string, string | undefined>();
    for (const claim of entry.claims) {
      const own = (claim.resource.patterns ?? []).length === 1 && claim.resource.patterns?.[0] === entry.path;
      const shared = holders.get(claim.resource_key) ?? 0;
      labels.set(claim.id, own ? (claim.mode === 'shared' && shared > 1 ? count(shared, 'holder') : firstName(claim.holder.member?.display_name ?? 'someone')) : undefined);
    }
    const bars = entry.claims.filter((claim, index) => entry.claims.findIndex((other) => other.resource_key === claim.resource_key) === index);
    const row: RowInfo = {entry, below: claimsBelow(entry.path), labels, holders, bars};
    rows.set(entry.path, row);
    const hasChildren = entry.kind !== 'file' && (entry.childCount > 0 || allLoaded > 0) && (!filtering || loaded.length > 0);
    return {
      id: entry.path,
      name: nodeName(entry.path, entry.kind),
      kind: entry.kind,
      hasChildren,
      children: allLoaded || filtering ? loaded.map(make) : undefined,
      more: !filtering && allLoaded > 0 && entry.childCount > allLoaded ? entry.childCount - allLoaded : undefined,
      description: describe(row),
    };
  };
  const roots = (children.get(root) ?? []).filter((entry) => !filtering || keep.has(entry.path)).map(make);
  return {roots, openForMatches, matchOrder, rows};
}

/** "src/api, directory, 1 claim: exclusive, Ana Ruiz, until 10:52, 1 waiting". */
export function describeRow(row: RowInfo, now: Date, zone: string, expanded: boolean): string {
  const {entry} = row;
  const kind = entry.kind === 'dir' ? 'directory' : entry.kind === 'pattern' ? 'pattern' : 'file';
  const parts = [`${entry.path}, ${kind}`];
  if (row.bars.length) {
    const claims = row.bars.map((claim) => {
      const holders = entry.claims.filter((other) => other.resource_key === claim.resource_key).map((other) => other.holder.member?.display_name ?? 'someone');
      const words = [claim.state === 'waiting' ? 'waiting' : claim.mode, holders.length > 1 ? `${count(holders.length, 'holder')}: ${listOf(holders)}` : holders[0]];
      if (claim.lease_end && claim.state !== 'waiting') words.push(`until ${absoluteTime(new Date(claim.lease_end.at), now, zone)}`);
      if (claim.queue_length > 0) words.push(`${claim.queue_length} waiting`);
      if (claimPattern(claim) !== entry.path) words.push(`on ${claimPattern(claim)}`);
      return words.join(', ');
    });
    parts.push(`${count(row.bars.length, 'claim')}: ${claims.join('; ')}`);
  }
  if (!expanded && row.below > 0) parts.push(`${count(row.below, 'claim')} below`);
  if (entry.touchedAt) parts.push(`touched ${absoluteTime(new Date(entry.touchedAt), now, zone)}`);
  return parts.join(', ');
}

/** The claims of one source: the claim's own source, or claims that name none. */
export function inSource(claims: readonly Claim[], source: {readonly normalized_url: string; readonly display_url: string} | null): Claim[] {
  if (!source) return [...claims];
  return claims.filter((claim) => !claim.resource.source || claim.resource.source === source.normalized_url || claim.resource.source === source.display_url);
}

const live = (claim: Claim) => claim.state === 'granted' || claim.state === 'waiting';

/** Claims as the map counts them: granted ones, a shared resource with several holders once. */
export function claimCount(claims: readonly Claim[]): number {
  return new Set(claims.filter((claim) => claim.state === 'granted').map((claim) => claim.resource_key)).size;
}

/** "Ben Okafor waits for src/api/users.py" for each waiting request, in queue order. */
function waits(claims: readonly Claim[]): string[] {
  return claims
    .filter((claim) => claim.state === 'waiting')
    .sort((a, b) => (a.queue_position ?? 0) - (b.queue_position ?? 0) || a.id.localeCompare(b.id))
    .map((claim) => `${claim.holder.member?.display_name ?? 'Someone'} waits for ${claimPattern(claim)}`);
}

/**
 * The claims map's answer: "7 claims in Payments. 1 has someone waiting: Ben Okafor waits for src/api/users.py."
 * Parked claims say whose next session adopts them. The counts are the claims the map lists.
 */
export function mapAnswer(claims: readonly Claim[], project: string): string {
  // A shared resource with several holders is one claim on the map; waiting requests are not claims yet.
  const byResource = new Map<string, Claim>();
  for (const claim of claims) if (claim.state === 'granted' && !byResource.has(claim.resource_key)) byResource.set(claim.resource_key, claim);
  const listed = [...byResource.values()];
  if (!listed.length) return `No claims in ${project} right now.`;
  const head = `${count(listed.length, 'claim')} in ${project}.`;
  const waited = listed.filter((claim) => claim.state === 'granted' && claim.queue_length > 0).length;
  const waiting = waits(claims.filter(live));
  const parked = listed.filter((claim) => claim.lease_class === 'parked');
  const waitedText = waited === 1 ? '1 has someone waiting' : `${waited} have someone waiting`;
  if (parked.length) {
    const owners = [...new Set(parked.map((claim) => claim.holder.member?.display_name ?? 'someone'))];
    const owner = owners.length === 1 ? owners[0] : `${owners.length} people`;
    const whose = owners.length === 1 ? `${firstName(owners[0])}’s next session` : 'their next sessions';
    const parkedText = `${parked.length === 1 ? '1 is' : `${parked.length} are`} parked for ${owner} until ${whose} in ${project}`;
    return waited ? `${head} ${parkedText}; ${waitedText}.` : `${head} ${parkedText}.`;
  }
  if (!waited) return `${head} No one waits for any of them.`;
  const shown = waiting.slice(0, 3);
  const more = waiting.length > shown.length ? `; and ${waiting.length - shown.length} more` : '';
  return `${head} ${waitedText}: ${shown.join('; ')}${more}.`;
}

/** Every directory that has children, for Expand all. */
export function expandable(entries: ReadonlyMap<string, MapEntry>): Set<string> {
  return new Set([...entries.values()].filter((entry) => entry.kind !== 'file' && entry.childCount > 0).map((entry) => entry.path));
}

export type SortKey = 'path' | 'mode' | 'holder' | 'until' | 'waiting';

/** The claims table, sorted by one column; ties keep the path order, so the order is stable. */
export function sortClaims(claims: readonly Claim[], key: SortKey, direction: 'ascending' | 'descending'): Claim[] {
  const value = (claim: Claim): string | number => {
    switch (key) {
      case 'path':
        return claimPattern(claim);
      case 'mode':
        return claim.state === 'waiting' ? 'waiting' : claim.mode;
      case 'holder':
        return claim.holder.member?.display_name ?? '';
      case 'until':
        return claim.lease_end ? new Date(claim.lease_end.at).getTime() : Number.POSITIVE_INFINITY;
      case 'waiting':
        return claim.state === 'waiting' ? -(claim.queue_position ?? 0) : claim.queue_length;
    }
  };
  const sign = direction === 'ascending' ? 1 : -1;
  return [...claims].sort((a, b) => {
    const left = value(a);
    const right = value(b);
    const compared = typeof left === 'number' && typeof right === 'number' ? left - right : String(left).localeCompare(String(right));
    return sign * compared || claimPattern(a).localeCompare(claimPattern(b)) || a.id.localeCompare(b.id);
  });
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


/** The policy note of a path: "exempt: never claimed automatically" or "shared by default", or null. */
export function policyNote(path: string, exempt: readonly string[], shared: readonly string[]): string | null {
  if (exempt.some((pattern) => patternCovers(pattern, path))) return 'exempt: never claimed automatically';
  if (shared.some((pattern) => patternCovers(pattern, path))) return 'shared by default';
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
