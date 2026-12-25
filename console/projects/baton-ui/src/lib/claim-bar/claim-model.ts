import type {Claim} from '../api';
import {documentName, resourceWords} from '../claim-pill/claim-words';
import {listOf} from '../text/words';

export type {Claim};
export type ClaimStyle = 'exclusive' | 'shared' | 'intent' | 'waiting' | 'parked';

/**
 * How a claim is drawn: a waiting request in violet, a claim parked for a member's next session as a violet
 * outline, otherwise by its mode.
 */
export function claimStyle(claim: Pick<Claim, 'mode' | 'state'> & Partial<Pick<Claim, 'lease_class'>>): ClaimStyle {
  if (claim.state === 'waiting') return 'waiting';
  if (claim.lease_class === 'parked') return 'parked';
  return claim.mode;
}

type Named = Pick<Claim, 'resource'> & Partial<Pick<Claim, 'source'>>;

/**
 * A claim on a part of something, split into the part and the whole it is in: a section and its document, a
 * partition and its dataset. Null for a claim on a whole thing, which has one name.
 */
function partOf(claim: Named): {readonly part: string; readonly whole: string} | null {
  const resource = claim.resource;
  if (resource.kind === 'doc_part') return resource.document || resource.uri ? {part: resourceWords(resource, claim.source).label, whole: documentName(resource)} : null;
  const dataset = resource.kind === 'dataset' ? resource.dataset : undefined;
  const partition = (dataset?.partition ?? []).map((part) => `${part.key}=${part.value}`).join(', ');
  return dataset && partition ? {part: partition, whole: `${dataset.namespace}.${dataset.name}`} : null;
}

/**
 * What a claim covers, as a pill, a table cell and the In use tree name it (console.md, Claims of every kind, D266):
 * the patterns of a path claim, a document's name, a section after its document (EU fee report.docx ›
 * 3 Fees by country), a dataset or a partition and a question, topic or deliverable with their kind in words
 * (Question: eu-fees-de). The words come from resourceWords, as Live and the live board name the same claim.
 * A sentence names it with claimInSentence instead.
 */
export function claimPattern(claim: Named): string {
  const split = partOf(claim);
  if (!split) return resourceWords(claim.resource, claim.source).label;
  return claim.resource.kind === 'dataset' ? `Partition: ${split.whole} › ${split.part}` : `${split.whole} › ${split.part}`;
}

/**
 * What a claim covers, as a sentence names it: a part first, then what it is in (3 Fees by country in EU fee
 * report.docx, region=eu in sales.orders), so the sentence reads most specific first; any other claim as its pill
 * names it. Every sentence about a claim, toast and dialog heading included, takes its name from here.
 */
export function claimInSentence(claim: Named): string {
  const split = partOf(claim);
  return split ? `${split.part} in ${split.whole}` : claimPattern(claim);
}

/** What the parts of one kind are called when the ones past the first 2 are counted ("and 2 more sections"). */
const PART_KINDS: Readonly<Record<string, string>> = {heading: 'sections', slide: 'slides', page: 'pages', sheet: 'sheets', range: 'ranges', named_range: 'ranges'};

interface PartGroup {
  readonly parts: Named[];
  readonly kinds: Set<string>;
}

/** The whole a part is in, as one key (its document's id or address, or its dataset), and the part's kind in words. */
function groupOf(claim: Named): {readonly key: string; readonly kind: string} | null {
  if (!partOf(claim)) return null;
  const resource = claim.resource;
  if (resource.kind === 'dataset') return {key: `dataset:${resource.dataset?.namespace}.${resource.dataset?.name}`, kind: 'partitions'};
  return {key: `doc:${resource.document || resource.uri}`, kind: PART_KINDS[resource.part?.scheme ?? ''] ?? 'parts'};
}

/** A group of parts of one whole, named once after them: up to 3 parts by name, past 3 the first 2 and a count. */
function groupWords({parts, kinds}: PartGroup): string {
  if (parts.length === 1) return claimInSentence(parts[0]);
  const whole = partOf(parts[0])!.whole;
  const names = parts.map((part) => partOf(part)!.part);
  if (names.length <= 3) return `${listOf(names)} in ${whole}`;
  const kind = kinds.size === 1 ? [...kinds][0] : 'parts';
  return `${names[0]}, ${names[1]} and ${names.length - 2} more ${kind} in ${whole}`;
}

/**
 * Several claims in one sentence (console.md, Claims in sentences): the parts of one document, or the partitions of
 * one dataset, grouped under it in its first part's place (2 Market size and 3 Fees by country in EU fee
 * report.docx, and Launch checklist.docx); past 3 parts the first 2 named and the rest counted by their kind (and 2
 * more sections in ..., parts when the kinds differ). When a group has its own "and", the list's last join takes a
 * comma, so the reader sees where the group ends. Any other claim keeps its sentence name, and a string is a claim
 * already in words. Pills, cells, the In use tree, the claim sheet's queue rows and inbox row titles name each claim
 * on its own instead.
 */
export function claimsInSentence(claims: readonly (Named | string)[]): string {
  const entries: (string | PartGroup)[] = [];
  const groups = new Map<string, PartGroup>();
  for (const claim of claims) {
    if (typeof claim === 'string') {
      entries.push(claim);
      continue;
    }
    const group = groupOf(claim);
    if (!group) {
      entries.push(claimInSentence(claim));
      continue;
    }
    const found = groups.get(group.key);
    if (found) {
      found.parts.push(claim);
      found.kinds.add(group.kind);
      continue;
    }
    const fresh: PartGroup = {parts: [claim], kinds: new Set([group.kind])};
    groups.set(group.key, fresh);
    entries.push(fresh);
  }
  const names = entries.map((entry) => (typeof entry === 'string' ? entry : groupWords(entry)));
  const ownAnd = entries.some((entry) => typeof entry !== 'string' && entry.parts.length > 1);
  if (names.length < 2 || !ownAnd) return listOf(names);
  return `${names.slice(0, -1).join(', ')}, and ${names[names.length - 1]}`;
}

/** Whether a claim's name is a key people type or copy (a git path), drawn in the code face; plain words are not. */
export function claimIsKey(claim: Pick<Claim, 'resource'> & Partial<Pick<Claim, 'source'>>): boolean {
  return resourceWords(claim.resource, claim.source).key;
}
