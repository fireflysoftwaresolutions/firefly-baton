import type {Claim} from '../api';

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
 * What a claim covers, in the words on its pill: the patterns of a path claim, a document part's label, a dataset
 * partition, or the named resource. Kept as one function so every surface labels new kinds of claims the same way.
 */
export function claimPattern(claim: Pick<Claim, 'resource'>): string {
  const resource = claim.resource;
  switch (resource.kind) {
    case 'path':
      return (resource.patterns ?? []).join(', ') || 'the whole repository';
    case 'doc':
      return resource.uri ?? resource.document ?? 'a document';
    case 'doc_part': {
      const where = resource.part?.label ?? resource.part?.path?.join('/') ?? resource.part?.sheet ?? resource.part?.range ?? 'a part';
      const document = resource.document ?? resource.uri;
      return document ? `${where} in ${document}` : where;
    }
    case 'dataset': {
      const dataset = resource.dataset;
      if (!dataset) return 'a dataset';
      const partition = (dataset.partition ?? []).map((part) => `${part.key}=${part.value}`).join(', ');
      return `${dataset.namespace}.${dataset.name}${partition ? ` (${partition})` : ''}`;
    }
    case 'named':
      return resource.named ?? 'a named resource';
    case 'item':
      return resource.item ?? 'a work item';
    case 'activity':
      return resource.activity ?? 'an activity';
    default:
      return 'a resource';
  }
}
