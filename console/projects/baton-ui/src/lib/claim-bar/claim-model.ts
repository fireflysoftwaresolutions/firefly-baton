import type {Claim} from '../api';
import {documentName, resourceWords} from '../claim-pill/claim-words';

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

/** Whether a claim's name is a key people type or copy (a git path), drawn in the code face; plain words are not. */
export function claimIsKey(claim: Pick<Claim, 'resource'> & Partial<Pick<Claim, 'source'>>): boolean {
  return resourceWords(claim.resource, claim.source).key;
}
