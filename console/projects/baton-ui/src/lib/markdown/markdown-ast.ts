import {Lexer, Token, Tokens} from 'marked';

// A safe subset of Markdown for plan bodies (C-FE-01): headings, paragraphs, lists with tasks, quotes, tables, code
// and rules; inline text, emphasis, code, line breaks and links with http: or https: targets. Raw HTML stays text.

export type MdInline =
  | {readonly kind: 'text'; readonly text: string}
  | {readonly kind: 'strong' | 'em' | 'del'; readonly children: readonly MdInline[]}
  | {readonly kind: 'code'; readonly text: string}
  | {readonly kind: 'br'}
  | {readonly kind: 'link'; readonly href: string; readonly children: readonly MdInline[]}
  | {readonly kind: 'anchor'; readonly id: string};

export type MdBlock =
  | {readonly kind: 'heading'; readonly level: 2 | 3 | 4 | 5 | 6; readonly id: string; readonly anchor: string | null; readonly children: readonly MdInline[]}
  | {readonly kind: 'paragraph'; readonly anchor: string | null; readonly children: readonly MdInline[]}
  | {readonly kind: 'list'; readonly ordered: boolean; readonly start: number; readonly items: readonly MdListItem[]}
  | {readonly kind: 'quote'; readonly blocks: readonly MdBlock[]}
  | {readonly kind: 'code'; readonly text: string; readonly lang: string | null}
  | {readonly kind: 'table'; readonly label: string; readonly header: readonly MdCell[]; readonly rows: readonly MdRow[]}
  | {readonly kind: 'rule'};

export interface MdListItem {
  readonly task: boolean;
  readonly checked: boolean;
  readonly anchor: string | null;
  readonly blocks: readonly MdBlock[];
}

export interface MdCell {
  readonly align: 'left' | 'center' | 'right' | null;
  readonly children: readonly MdInline[];
}

/** A table body row: its cells, and the requirement id it anchors when its first cell is exactly one. */
export interface MdRow {
  readonly anchor: string | null;
  readonly cells: readonly MdCell[];
}

/** Requirement and criterion ids that get an anchor and a "Trace" link: R4, R4.3, AC-12, NFR-12. */
const ANCHOR = /^\s*(?:\*\*)?((?:R\d+(?:\.\d+)*)|(?:(?:AC|NFR|EC|UC)-\d+))\b/;

/**
 * A table row's anchor (ADR 0056): its first cell is exactly R<n>, R<n>.<m> or AC-<n>, bold or not, with the bounds
 * the server reads (1 to 4 digits after R and after the dot, 1 to 5 after AC-); anything else in the cell is a mention.
 */
const ROW_ANCHOR = /^(?:(R\d{1,4}(?:\.\d{1,4})?|AC-\d{1,5})|\*\*(R\d{1,4}(?:\.\d{1,4})?|AC-\d{1,5})\*\*)$/;

const SAFE_LINK = /^https?:\/\//i;

function decode(text: string): string {
  // marked keeps character references in text; render them as the characters they stand for, as text.
  return text
    .replace(/&#(\d+);/g, (_, code: string) => String.fromCodePoint(Number(code)))
    .replace(/&#x([0-9a-f]+);/gi, (_, code: string) => String.fromCodePoint(parseInt(code, 16)))
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');
}

function inline(tokens: readonly Token[] | undefined): MdInline[] {
  const out: MdInline[] = [];
  for (const token of tokens ?? []) {
    switch (token.type) {
      case 'strong':
      case 'em':
      case 'del':
        out.push({kind: token.type, children: inline((token as Tokens.Strong).tokens)});
        break;
      case 'codespan':
        out.push({kind: 'code', text: decode((token as Tokens.Codespan).text)});
        break;
      case 'br':
        out.push({kind: 'br'});
        break;
      case 'link': {
        const link = token as Tokens.Link;
        const children = inline(link.tokens);
        if (SAFE_LINK.test(link.href)) out.push({kind: 'link', href: link.href, children});
        else out.push(...children, {kind: 'text', text: ` (${link.href})`});
        break;
      }
      case 'image': {
        const image = token as Tokens.Image;
        out.push({kind: 'text', text: `[image: ${image.text || image.href}]`});
        break;
      }
      case 'text': {
        const text = token as Tokens.Text;
        if (text.tokens?.length) out.push(...inline(text.tokens));
        else out.push({kind: 'text', text: decode(text.text)});
        break;
      }
      case 'escape':
        out.push({kind: 'text', text: decode((token as Tokens.Escape).text)});
        break;
      default:
        // Raw HTML and anything else: the characters as they were written.
        out.push({kind: 'text', text: token.raw});
    }
  }
  return out;
}

function anchorOf(text: string): string | null {
  return ANCHOR.exec(text)?.[1] ?? null;
}

function rowAnchorOf(first: Tokens.TableCell | undefined): string | null {
  const match = ROW_ANCHOR.exec(first?.text.trim() ?? '');
  return match ? (match[1] ?? match[2]) : null;
}

function slug(text: string, used: Map<string, number>): string {
  const base =
    text
      .toLowerCase()
      .replace(/[^\p{L}\p{N}\s-]/gu, '')
      .trim()
      .replace(/\s+/g, '-') || 'section';
  const seen = used.get(base) ?? 0;
  used.set(base, seen + 1);
  return seen ? `${base}-${seen}` : base;
}

interface Walk {
  readonly used: Map<string, number>;
  readonly shift: number;
  /** The last heading's text, which names the tables under it. */
  heading: string | null;
}

/**
 * Where blocks sit in the document: the columns the list items around them indent their lines by, and whether a
 * quote holds them. A table's rows are anchors only outside a quote and under four columns (ADR 0056 decision 3).
 */
interface Place {
  readonly indent: number;
  readonly quoted: boolean;
}

/** The columns a list item indents its content by, read from its first line as marked reads it. */
function contentIndent(item: Tokens.ListItem): number {
  const start = /^( {0,3}(?:[*+-]|\d{1,9}[.)]))([ \t]*)(.?)/.exec(item.raw);
  if (!start) return 0;
  const bullet = start[1].length;
  if (!start[3]) return bullet + 1;
  let column = bullet;
  for (const space of start[2]) column += space === '\t' ? 4 - (column % 4) : 1;
  const gap = column - bullet;
  return bullet + (gap > 4 ? 1 : gap);
}

/** Whether a line of a table, `indent` columns into the document, starts under four columns. */
function underFourColumns(line: string, indent: number): boolean {
  return indent + (/^ */.exec(line)?.[0].length ?? 0) < 4;
}

function blocks(tokens: readonly Token[], walk: Walk, place: Place = {indent: 0, quoted: false}): MdBlock[] {
  const out: MdBlock[] = [];
  const {used, shift} = walk;
  for (const token of tokens) {
    switch (token.type) {
      case 'heading': {
        const heading = token as Tokens.Heading;
        walk.heading = decode(heading.text).replace(/[*_`]/g, '');
        const level = Math.min(6, Math.max(2, heading.depth + shift)) as 2 | 3 | 4 | 5 | 6;
        const anchor = anchorOf(heading.text);
        out.push({kind: 'heading', level, id: anchor ?? slug(decode(heading.text), used), anchor, children: inline(heading.tokens)});
        break;
      }
      case 'paragraph': {
        const paragraph = token as Tokens.Paragraph;
        out.push({kind: 'paragraph', anchor: anchorOf(paragraph.text), children: inline(paragraph.tokens)});
        break;
      }
      case 'text': {
        const text = token as Tokens.Text;
        out.push({kind: 'paragraph', anchor: anchorOf(text.text), children: text.tokens ? inline(text.tokens) : [{kind: 'text', text: decode(text.text)}]});
        break;
      }
      case 'list': {
        const list = token as Tokens.List;
        out.push({
          kind: 'list',
          ordered: list.ordered,
          start: typeof list.start === 'number' ? list.start : 1,
          items: list.items.map((item) => {
            const anchor = anchorOf(item.text);
            const inner = blocks(item.tokens.filter((t) => t.type !== 'checkbox'), walk, {...place, indent: place.indent + contentIndent(item)});
            // The item carries the anchor and its Trace link; its first paragraph must not repeat them.
            const [first, ...rest] = inner;
            const clean = anchor && first?.kind === 'paragraph' ? [{...first, anchor: null}, ...rest] : inner;
            return {task: item.task, checked: Boolean(item.checked), anchor, blocks: clean};
          }),
        });
        break;
      }
      case 'blockquote':
        out.push({kind: 'quote', blocks: blocks((token as Tokens.Blockquote).tokens, walk, {...place, quoted: true})});
        break;
      case 'code': {
        const code = token as Tokens.Code;
        out.push({kind: 'code', text: code.text, lang: code.lang || null});
        break;
      }
      case 'table': {
        const table = token as Tokens.Table;
        const cell = (c: Tokens.TableCell): MdCell => ({align: c.align, children: inline(c.tokens)});
        // Its lines: the header, the delimiter, then one for each row. The first row at four columns or more ends the
        // table for the server, so neither it nor any row after it is an anchor.
        const lines = table.raw.split('\n');
        let read = !place.quoted && underFourColumns(lines[0], place.indent) && underFourColumns(lines[1] ?? '', place.indent);
        const rows = table.rows.map((row, n) => {
          read &&= underFourColumns(lines[n + 2] ?? '', place.indent);
          return {anchor: read ? rowAnchorOf(row[0]) : null, cells: row.map(cell)};
        });
        out.push({kind: 'table', label: walk.heading ? `${walk.heading} table` : 'Table', header: table.header.map(cell), rows});
        break;
      }
      case 'hr':
        out.push({kind: 'rule'});
        break;
      case 'space':
        break;
      default:
        if (token.raw.trim()) out.push({kind: 'paragraph', anchor: null, children: [{kind: 'text', text: token.raw}]});
    }
  }
  return out;
}

/**
 * Parses Markdown into the safe block tree. `topLevel` is the heading level a document's `#` maps to, so a plan's
 * headings sit under the page's own h1.
 */
export function parseMarkdown(markdown: string, topLevel = 2): MdBlock[] {
  const tokens = new Lexer({gfm: true, breaks: false}).lex(markdown);
  return blocks(tokens, {used: new Map(), shift: topLevel - 1, heading: null});
}
