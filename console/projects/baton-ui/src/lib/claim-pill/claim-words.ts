import type {Claim} from '../api';
import type {IconName} from '../../brand/icons';

/** How a claim is drawn on its pill: the mode, or where it stands when it is not a live hold. */
export type PillMode = 'exclusive' | 'shared' | 'intent' | 'waiting' | 'parked' | 'conflict' | 'expired';

/** A claimed resource as a person names it: the pill's short label, its kind, and where it lives. */
export interface ResourceWords {
  /** The shortest name: "3 Fees by country", "sales.orders", "question:eu-fees-de", "src/fees/caps/**". */
  readonly label: string;
  /** Whether the label is a key people type or copy, drawn in mono. */
  readonly key: boolean;
  /** What it is and where: "Section of EU fee report.docx", "Dataset sales.orders, partition region=EU". */
  readonly where: string;
  /** The same in a phrase after the name, for accessible names: "section of EU fee report.docx". */
  readonly phrase: string;
  readonly icon: IconName;
}

const MODE_ICONS: Record<PillMode, IconName> = {
  exclusive: 'lock',
  shared: 'users',
  intent: 'pencil-line',
  waiting: 'hourglass',
  parked: 'handshake',
  conflict: 'triangle-alert',
  expired: 'timer-off',
};

const MODE_WORDS: Record<PillMode, string> = {
  exclusive: 'exclusive',
  shared: 'shared',
  intent: 'intent',
  waiting: 'waiting',
  parked: 'parked',
  conflict: 'refused',
  expired: 'expired',
};

export function pillMode(claim: Pick<Claim, 'mode' | 'state' | 'lease_class'>): PillMode {
  switch (claim.state) {
    case 'waiting':
      return 'waiting';
    case 'denied':
      return 'conflict';
    case 'expired':
    case 'released':
    case 'broken':
    case 'transferred':
      return 'expired';
  }
  if (claim.lease_class === 'parked') return 'parked';
  return claim.mode;
}

export function modeIcon(mode: PillMode): IconName {
  return MODE_ICONS[mode];
}

export function modeWord(mode: PillMode): string {
  return MODE_WORDS[mode];
}

/**
 * A document's name from its address or id: ".../sites/pricing/EU fee report.docx" → "EU fee report.docx", and a
 * provider id with no address, "sharepoint:pricing/EU-fee-report.docx" → "EU-fee-report.docx". The whole id stays in the
 * claim's trace.
 */
export function documentName(resource: Claim['resource']): string {
  const uri = resource.uri;
  if (uri) {
    const last = lastSegment(uri);
    if (last) return safeDecode(last);
  }
  const document = resource.document;
  if (!document) return 'a document';
  // A provider's prefix is a lowercase scheme right before the id ("sharepoint:", "gdrive:"); a title such as
  // "Q4: plan.docx" keeps its colon.
  const last = lastSegment(document.replace(/^[a-z][a-z0-9+.-]*:(?=\S)/, ''));
  return last ? safeDecode(last) : document;
}

function lastSegment(path: string): string | undefined {
  return path.split(/[/\\]/).filter(Boolean).pop();
}

function safeDecode(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

/** "github.com/acme/fee-engine" → "acme/fee-engine". */
function repository(source: string | undefined): string | null {
  if (!source) return null;
  return source.replace(/^[a-z]+:\/\//, '').replace(/^[^/]+\.[a-z]+\//, '');
}

const NAMED_KINDS: Record<string, {readonly word: string; readonly icon: IconName}> = {
  question: {word: 'Question', icon: 'circle-question-mark'},
  topic: {word: 'Topic', icon: 'hash'},
  environment: {word: 'Environment', icon: 'cloud'},
};

/**
 * The words for a claimed resource, the same on every surface. Pass the claim's `source` so a path names its kind of
 * place: files in a watched folder, or a path in a repository only when the source is git.
 */
export function resourceWords(resource: Claim['resource'], source?: Claim['source']): ResourceWords {
  switch (resource.kind) {
    case 'doc_part': {
      const path = resource.part?.path ?? [];
      const label = path.length === 1 ? path[0] : (resource.part?.label ?? path.join('/')) || resource.part?.sheet || resource.part?.range || 'a part';
      const document = documentName(resource);
      return {label, key: false, where: `Section of ${document}`, phrase: `section of ${document}`, icon: 'file-type'};
    }
    case 'doc': {
      const document = documentName(resource);
      const deck = /\.(pptx?|key|odp)$/i.test(document);
      return {label: document, key: false, where: deck ? 'Presentation' : 'Document', phrase: deck ? 'presentation' : 'document', icon: deck ? 'presentation' : 'file-type'};
    }
    case 'dataset': {
      const dataset = resource.dataset;
      const name = dataset ? `${dataset.namespace}.${dataset.name}` : 'a dataset';
      const partition = (dataset?.partition ?? []).map((part) => `${part.key}=${part.value}`).join(', ');
      // Plain words: the kind first, never code type (D266).
      return {
        label: `Dataset: ${name}`,
        key: false,
        where: partition ? `Dataset, partition ${partition}` : 'Dataset',
        phrase: partition ? `dataset, partition ${partition}` : 'dataset',
        icon: 'database',
      };
    }
    case 'named': {
      const named = resource.named ?? 'a named resource';
      const [prefix, ...rest] = named.split(':');
      const kind = NAMED_KINDS[prefix];
      // Plain words: the kind first ("Question: eu-fees-de"), never code type (D266).
      if (kind && rest.length) return {label: `${kind.word}: ${rest.join(':')}`, key: false, where: kind.word, phrase: kind.word.toLowerCase(), icon: kind.icon};
      return {label: named, key: true, where: 'Named resource', phrase: 'named resource', icon: 'tag'};
    }
    case 'path': {
      const patterns = (resource.patterns ?? []).join(', ');
      if (source?.kind === 'folder') {
        return {label: patterns || 'the whole folder', key: !!patterns, where: `Files in the folder ${source.name}`, phrase: `in the folder ${source.name}`, icon: 'folder-sync'};
      }
      const repo = repository(source?.name ?? resource.source);
      return {
        label: patterns || 'the whole repository',
        // Only a pattern is code type; "the whole repository" is words.
        key: !!patterns,
        where: repo ? `Path in the repository ${repo}` : 'Path',
        phrase: repo ? `in ${repo}` : 'path',
        icon: 'folder-git-2',
      };
    }
    case 'item':
      return {label: resource.item ?? 'a work item', key: true, where: 'Work item', phrase: 'work item', icon: 'list-checks'};
    case 'activity':
      return {label: resource.activity ?? 'an activity', key: true, where: 'Activity', phrase: 'activity', icon: 'route'};
    default:
      return {label: 'a resource', key: false, where: 'Resource', phrase: 'resource', icon: 'tag'};
  }
}
