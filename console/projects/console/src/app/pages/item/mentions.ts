import type {Comment} from 'baton-ui';

/**
 * A member's handle as the server derives it to resolve mentions (CommentWrite): the display name in NFC, case
 * folded, each run of characters other than letters and digits replaced by one hyphen.
 */
export function memberHandle(displayName: string): string {
  return displayName
    .normalize('NFC')
    .toLocaleLowerCase('en-US')
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-+|-+$/g, '');
}

export type MentionPart = {readonly kind: 'text'; readonly text: string} | {readonly kind: 'mention'; readonly name: string};

/**
 * Splits a comment into text and the mentions the server resolved when it was written: an `@handle` becomes the
 * member's or team's name, shown with the mention icon; a handle that did not resolve stays as written.
 */
export function splitMentions(text: string, mentions: Comment['mentions']): MentionPart[] {
  const names = new Map<string, string>();
  for (const mention of mentions ?? []) {
    if (mention.member) names.set(memberHandle(mention.member.display_name), mention.member.display_name);
    if (mention.team) names.set(memberHandle(mention.team), mention.team);
  }
  const parts: MentionPart[] = [];
  let last = 0;
  for (const match of text.matchAll(/(^|[^\p{L}\p{N}@._-])@([\p{L}\p{N}]+(?:-[\p{L}\p{N}]+)*)/gu)) {
    const name = names.get(match[2]);
    if (!name) continue;
    const at = (match.index ?? 0) + match[1].length;
    if (at > last) parts.push({kind: 'text', text: text.slice(last, at)});
    parts.push({kind: 'mention', name});
    last = at + 1 + match[2].length;
  }
  if (last < text.length) parts.push({kind: 'text', text: text.slice(last)});
  return parts;
}

/** The `@query` the reader is typing at the caret, or null when the caret is not in a mention. */
export function activeMention(text: string, caret: number): {start: number; query: string} | null {
  const before = text.slice(0, caret);
  const match = /(^|[\s(])@([\p{L}\p{N}-]*)$/u.exec(before);
  if (!match) return null;
  return {start: caret - match[2].length - 1, query: match[2]};
}

/** Replaces the typed `@query` with the chosen handle and a space; returns the new text and caret. */
export function insertMention(text: string, at: {start: number; query: string}, handle: string): {text: string; caret: number} {
  const inserted = `@${handle} `;
  const after = text.slice(at.start + 1 + at.query.length);
  return {text: text.slice(0, at.start) + inserted + after, caret: at.start + inserted.length};
}
