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

/**
 * What a claim covers, as a person names it, in a pill and in a sentence alike (console.md, Claims of every kind,
 * D266): the patterns of a path claim, a document's name, a section after its document (EU fee report.docx ›
 * 3 Fees by country), a dataset or a partition and a question, topic or deliverable with their kind in words
 * (Question: eu-fees-de). The words come from resourceWords, as Live and the live board name the same claim.
 */
export function claimPattern(claim: Pick<Claim, 'resource'> & Partial<Pick<Claim, 'source'>>): string {
  const resource = claim.resource;
  const words = resourceWords(resource, claim.source);
  if (resource.kind === 'doc_part') return resource.document || resource.uri ? `${documentName(resource)} › ${words.label}` : words.label;
  const partition = resource.kind === 'dataset' ? (resource.dataset?.partition ?? []).map((part) => `${part.key}=${part.value}`).join(', ') : '';
  if (resource.kind === 'dataset' && resource.dataset && partition) return `Partition: ${resource.dataset.namespace}.${resource.dataset.name} › ${partition}`;
  return words.label;
}

/** Whether a claim's name is a key people type or copy (a git path), drawn in the code face; plain words are not. */
export function claimIsKey(claim: Pick<Claim, 'resource'> & Partial<Pick<Claim, 'source'>>): boolean {
  return resourceWords(claim.resource, claim.source).key;
}
