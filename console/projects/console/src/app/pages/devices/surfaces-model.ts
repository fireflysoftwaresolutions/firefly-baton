import {listOf, possessive, type SurfaceContact, type SurfaceSwitches} from 'baton-ui';

// The words of Surfaces and Whom to ask (console.md, "Surfaces, and whom a refused agent's member is told to ask",
// R38.25): which agent apps may reach the organization, and the sentence a refused agent passes on to its member,
// built by the same rule as the server (identity/domain/organization.py), so the preview, the reason dialog, the
// toast and My agents say what the agent says.

export type SurfaceKey = keyof SurfaceSwitches;
export type ContactSetting = SurfaceContact['setting'];

export interface SurfaceRow {
  readonly key: SurfaceKey;
  readonly name: string;
  readonly caption: string;
  /** The CLI's name for it: `baton org surface <slug> on --reason "…"`. */
  readonly slug: string;
  /** Its name in the refusal's first sentence, with its verb: "ChatGPT is turned off for Acme." */
  readonly refused: string;
  /** The company a refusal's names or text reach while it is off. */
  readonly vendor: string;
  /** "while the ChatGPT app is off" */
  readonly whileOff: string;
  /** Whose agent the preview's title names: "a member’s ChatGPT agent". */
  readonly agent: string;
}

/** The three surfaces an admin switches, in the order the page lists them. */
export const SURFACES: readonly SurfaceRow[] = [
  {
    key: 'claude_connectors',
    name: 'Claude connectors',
    caption: 'Claude in claude.ai, Claude Desktop and Cowork',
    slug: 'claude-connectors',
    refused: 'Claude connectors are',
    vendor: 'Anthropic',
    whileOff: 'while Claude connectors are off',
    agent: 'Claude agent',
  },
  {
    key: 'chatgpt_app',
    name: 'ChatGPT app',
    caption: 'baton’s app in ChatGPT',
    slug: 'chatgpt-app',
    refused: 'ChatGPT is',
    vendor: 'OpenAI',
    whileOff: 'while the ChatGPT app is off',
    agent: 'ChatGPT agent',
  },
  {
    key: 'api_tokens',
    name: 'API and SDK tokens',
    caption: 'Agents and scripts your team builds on baton’s API',
    slug: 'api-tokens',
    refused: 'API and SDK tokens are',
    vendor: 'whoever runs the agent',
    whileOff: 'while API and SDK tokens are off',
    agent: 'agent on an API token',
  },
];

/** The example the page gives while every surface is on. */
const EXAMPLE = SURFACES[1];

/** The setting the page's three option cards offer, in their order; the first is the default. */
export const SETTINGS: readonly {readonly setting: ContactSetting; readonly name: string; readonly default: boolean}[] = [
  {setting: 'nobody', name: 'The console', default: true},
  {setting: 'admins', name: 'Admins, by name', default: false},
  {setting: 'text', name: 'A contact you write', default: false},
];

export const CONTACT_LIMIT = 200;
/** The admins the setting admins names at most (EC-157). */
export const NAMED_ADMINS = 3;

/** The surfaces that are off now, in the page's order. */
export function offSurfaces(switches: SurfaceSwitches): SurfaceRow[] {
  return SURFACES.filter((one) => !switches[one.key]);
}

/** The surface the preview and the refusal speak of: the first that is off, else the example. */
function firstOff(switches: SurfaceSwitches): SurfaceRow {
  return offSurfaces(switches)[0] ?? EXAMPLE;
}

/** The text as the server stores it: the spaces (U+0020) at either end removed, and nothing else (EC-165). */
export function storedText(text: string): string {
  return text.replace(/^ +| +$/g, '');
}

/** A contact as the end of a sentence: a period added unless its last character already ends one (D572, D576). */
export function withFinalPeriod(text: string): string {
  return /[.!?…]$/u.test(text) ? text : `${text}.`;
}

/**
 * The code points the server refuses in a contact (the Security engineer's set, D609): controls, format characters
 * (direction controls, zero-width characters, the byte order mark, the soft hyphen, tags), line and paragraph
 * separators, surrogates, private use, and the other default-ignorable code points (variation selectors, fillers).
 * Unassigned code points are the server's alone to check: the set changes with the Unicode version.
 */
const REFUSED = new RegExp(
  // Each code point is refused on its own, combining marks too (U+034F, the variation selectors): nothing combines.
  // eslint-disable-next-line no-misleading-character-class
  '[' +
    [
      '\\u0000-\\u001f',
      '\\u007f-\\u009f',
      '\\u00ad',
      '\\u034f',
      '\\u0600-\\u0605',
      '\\u061c',
      '\\u06dd',
      '\\u070f',
      '\\u0890-\\u0891',
      '\\u08e2',
      '\\u115f-\\u1160',
      '\\u17b4-\\u17b5',
      '\\u180b-\\u180f',
      '\\u200b-\\u200f',
      '\\u2028-\\u202e',
      '\\u2060-\\u206f',
      '\\u3164',
      '\\ud800-\\uf8ff',
      '\\ufe00-\\ufe0f',
      '\\ufeff',
      '\\uffa0',
      '\\ufff0-\\ufffb',
      '\\u{110bd}',
      '\\u{110cd}',
      '\\u{13430}-\\u{1343f}',
      '\\u{1bca0}-\\u{1bca3}',
      '\\u{1d173}-\\u{1d17a}',
      '\\u{e0000}-\\u{e0fff}',
      '\\u{f0000}-\\u{ffffd}',
      '\\u{100000}-\\u{10fffd}',
    ].join('') +
    ']',
  'u',
);

/** Characters as the server counts them: code points, so an emoji is one. */
export const characters = (text: string) => [...text].length;

/**
 * What is wrong with a contact before it is sent, in the page's words; null when the server would take it. The
 * server checks the same rules after it trims the spaces, and its 422 names any it finds that this missed.
 */
export function contactProblem(raw: string): string | null {
  const text = storedText(raw);
  if (!text) return 'Write whom to ask, or choose another option.';
  const length = characters(text);
  if (length > CONTACT_LIMIT) return `Shorten it to ${CONTACT_LIMIT} characters; it has ${length}.`;
  if (REFUSED.test(text) || /^\s|\s$/u.test(text)) {
    return 'This contact holds a hidden control or direction character, often pasted from a document. Retype it, or paste it as plain text.';
  }
  return null;
}

/** The active admins as the setting names them: by display name, then id (EC-157). */
export function firstAdmins(admins: readonly {readonly id: string; readonly display_name: string}[]): string[] {
  return [...admins].sort((a, b) => a.display_name.localeCompare(b.display_name) || a.id.localeCompare(b.id)).map((one) => one.display_name);
}

/** A text with nothing left to show reads as the console's setting, as the server's sentence does (EC-158). */
function shownText(contact: SurfaceContact): string | null {
  if (contact.setting !== 'text' || contact.text === null) return null;
  const text = storedText(contact.text);
  return text.trim() ? text : null;
}

/**
 * The sentence that ends a refusal to a member's agent, by the server's rule: a contact's text, the first 3 admins
 * by name, or the console's; with no admin to name or a text with nothing to show, the console's (EC-158).
 */
export function whomToAsk(contact: SurfaceContact, organization: string, admins: readonly string[]): string {
  const text = shownText(contact);
  if (text !== null) return `${organization} says whom to ask: ${withFinalPeriod(text)}`;
  if (contact.setting === 'admins' && admins.length) return `Ask an admin of ${organization} to switch it on: ${admins.slice(0, NAMED_ADMINS).join(', ')}.`;
  return `Ask an admin of ${organization}; the console lists them.`;
}

/** The whole refusal the preview quotes: "ChatGPT is turned off for Acme. Ask an admin of Acme; …". */
export function refusalSentence(switches: SurfaceSwitches, organization: string, whom: string): string {
  return `${firstOff(switches).refused} turned off for ${organization}. ${whom}`;
}

/** "What a member’s ChatGPT agent is told now"; with every surface on, what it would be told. */
export function previewTitle(switches: SurfaceSwitches): string {
  const off = offSurfaces(switches)[0];
  return off ? `What a member’s ${off.agent} is told now` : `If you turn off the ${EXAMPLE.name}, a member’s agent is told`;
}

/** "The agent names up to 3 active admins: Lea Park, Omar Haddad." */
export function adminsCaption(admins: readonly string[]): string {
  return admins.length
    ? `The agent names up to ${NAMED_ADMINS} active admins: ${admins.slice(0, NAMED_ADMINS).join(', ')}.`
    : `The agent names up to ${NAMED_ADMINS} active admins.`;
}

/** "Raj Mehta is not named: the agent names the first 3 admins by name."; null with 3 or fewer. */
export function notNamedLine(admins: readonly string[]): string | null {
  const left = admins.slice(NAMED_ADMINS);
  if (!left.length) return null;
  return `${listOf(left)} ${left.length === 1 ? 'is' : 'are'} not named: the agent names the first ${NAMED_ADMINS} admins by name.`;
}

/** Whose company a name or a text reaches: the vendor of each surface that is off, or an example with every surface on. */
export function warningLine(what: 'names' | 'text', switches: SurfaceSwitches): string {
  const off = offSurfaces(switches);
  const subject = what === 'names' ? 'Their names reach' : 'This text reaches';
  const reach = off.length
    ? `${subject} the company that runs each refused agent: ${listOf(off.map((one) => `${one.vendor} ${one.whileOff}`))}.`
    : `${subject} the company that runs any agent baton refuses, such as ${EXAMPLE.vendor} if you turn off the ${EXAMPLE.name}.`;
  return what === 'text' ? `${reach} Name a team, a desk, a channel or a shared mailbox, not a person.` : reach;
}

/** What the reason dialog says before the reason: what a refused member is told, what leaves baton, who reads it. */
export function dialogLines(contact: SurfaceContact, organization: string, admins: readonly string[], switches: SurfaceSwitches): string[] {
  const readers = `Every member of ${organization} reads it on My agents. ${possessive(organization)} journal keeps it, with your name and your reason.`;
  const whom = whomToAsk(contact, organization, admins);
  if (shownText(contact) !== null) return [`From now on, a member whose agent is refused is told: “${whom}”`, warningLine('text', switches).replace(/ Name a team.*$/, ''), readers];
  if (contact.setting === 'admins' && admins.length) return [`From now on, a member whose agent is refused is told: “${whom}”`, warningLine('names', switches), readers];
  return [`From now on, a member whose agent is refused is told that the console lists ${possessive(organization)} admins. No name leaves baton.`, readers];
}

/** The toast once the setting is saved, in the words of what a refused agent now says. */
export function savedToast(contact: SurfaceContact, organization: string, admins: readonly string[]): string {
  const text = shownText(contact);
  if (text !== null) return `Whom to ask saved. A refused agent now says: ask ${withFinalPeriod(text)}`;
  if (contact.setting === 'admins' && admins.length) return `Whom to ask saved. A refused agent now names ${listOf(admins.slice(0, NAMED_ADMINS))}.`;
  return `Whom to ask saved. A refused agent now says the console lists ${possessive(organization)} admins.`;
}

/** "Acme’s admins are Lea Park and Omar Haddad." under a member's sentence: at most three, then how many more; none for a contact. */
export function adminsLine(contact: SurfaceContact, organization: string, admins: readonly string[]): string | null {
  if (shownText(contact) !== null || !admins.length) return null;
  const shown = admins.slice(0, NAMED_ADMINS);
  const more = admins.length - shown.length;
  const names = more ? `${shown.join(', ')} and ${more} more` : listOf(shown);
  return admins.length === 1 ? `${possessive(organization)} admin is ${names}.` : `${possessive(organization)} admins are ${names}.`;
}

/**
 * Whom the banner of a surface that is off tells a member to ask (D568): the console's and the admins' settings name
 * the admins, since the console is not the vendor; a contact gives its text.
 */
export function bannerWhom(contact: SurfaceContact, organization: string, admins: readonly string[]): string {
  const text = shownText(contact);
  if (text !== null) return `${organization} says whom to ask: ${withFinalPeriod(text)}`;
  if (!admins.length) return `Ask an ${organization} admin to turn them on.`;
  const shown = admins.slice(0, NAMED_ADMINS);
  const list = shown.length > 1 ? `${shown.slice(0, -1).join(', ')} or ${shown[shown.length - 1]}` : shown[0];
  const others = admins.length > NAMED_ADMINS ? `, or another ${organization} admin` : '';
  return `Ask ${list}, ${possessive(organization)} admin${admins.length > 1 ? 's' : ''}${others}, to turn them on.`;
}
