import type {SurfaceSwitches} from 'baton-ui';
import {
  SURFACES,
  adminsCaption,
  adminsLine,
  bannerWhom,
  contactProblem,
  dialogLines,
  firstAdmins,
  notNamedLine,
  previewTitle,
  refusalSentence,
  savedToast,
  storedText,
  warningLine,
  whomToAsk,
  withFinalPeriod,
} from './surfaces-model';

const chatgptOff: SurfaceSwitches = {claude_connectors: true, chatgpt_app: false, api_tokens: true};
const allOn: SurfaceSwitches = {claude_connectors: true, chatgpt_app: true, api_tokens: true};
const twoOff: SurfaceSwitches = {claude_connectors: false, chatgpt_app: false, api_tokens: true};
const admins = ['Lea Park', 'Omar Haddad'];

describe('surfaces model', () => {
  it('names the three surfaces as people do, with what each is and the command that switches it', () => {
    expect(SURFACES.map((one) => [one.name, one.caption, one.slug])).toEqual([
      ['Claude connectors', 'Claude in claude.ai, Claude Desktop and Cowork', 'claude-connectors'],
      ['ChatGPT app', 'baton’s app in ChatGPT', 'chatgpt-app'],
      ['API and SDK tokens', 'Agents and scripts your team builds on baton’s API', 'api-tokens'],
    ]);
  });

  it('ends a contact with one period, only when its last character ends no sentence (D572, D576)', () => {
    expect(withFinalPeriod('the IT service desk')).toBe('the IT service desk.');
    expect(withFinalPeriod('the IT service desk.')).toBe('the IT service desk.');
    expect(withFinalPeriod('ask the desk!')).toBe('ask the desk!');
    expect(withFinalPeriod('which desk?')).toBe('which desk?');
    expect(withFinalPeriod('the desk…')).toBe('the desk…');
    expect(withFinalPeriod('the desk (Slack.)')).toBe('the desk (Slack.).');
  });

  it('stores the contact as the server does: only the spaces at either end go', () => {
    expect(storedText('  the IT service desk  ')).toBe('the IT service desk');
    expect(storedText('\tthe desk')).toBe('\tthe desk');
  });

  it('builds the sentence a refused agent gives for each setting, by the server’s rule', () => {
    expect(whomToAsk({setting: 'nobody', text: null}, 'Acme', admins)).toBe('Ask an admin of Acme; the console lists them.');
    expect(whomToAsk({setting: 'admins', text: null}, 'Acme', admins)).toBe('Ask an admin of Acme to switch it on: Lea Park, Omar Haddad.');
    expect(whomToAsk({setting: 'text', text: 'the IT service desk, #baton-help in Slack'}, 'Acme', admins)).toBe('Acme says whom to ask: the IT service desk, #baton-help in Slack.');
    expect(whomToAsk({setting: 'text', text: 'the IT service desk.'}, 'Acme', admins)).toBe('Acme says whom to ask: the IT service desk.');
  });

  it('falls back to the console’s sentence when admins has nobody to name or a text has nothing to show (EC-158)', () => {
    expect(whomToAsk({setting: 'admins', text: null}, 'Acme', [])).toBe('Ask an admin of Acme; the console lists them.');
    expect(whomToAsk({setting: 'text', text: '   '}, 'Acme', admins)).toBe('Ask an admin of Acme; the console lists them.');
    expect(whomToAsk({setting: 'text', text: null}, 'Acme', admins)).toBe('Ask an admin of Acme; the console lists them.');
  });

  it('names at most 3 admins, by display name, and says who is left out (EC-157)', () => {
    const four = [
      {id: 'mbr_raj', display_name: 'Raj Mehta'},
      {id: 'mbr_lea', display_name: 'Lea Park'},
      {id: 'mbr_cara', display_name: 'Cara Lind'},
      {id: 'mbr_omar', display_name: 'Omar Haddad'},
    ];
    expect(firstAdmins(four)).toEqual(['Cara Lind', 'Lea Park', 'Omar Haddad', 'Raj Mehta']);
    expect(whomToAsk({setting: 'admins', text: null}, 'Acme', firstAdmins(four))).toBe('Ask an admin of Acme to switch it on: Cara Lind, Lea Park, Omar Haddad.');
    expect(notNamedLine(firstAdmins(four))).toBe('Raj Mehta is not named: the agent names the first 3 admins by name.');
    expect(notNamedLine(admins)).toBeNull();
    expect(adminsCaption(admins)).toBe('The agent names up to 3 active admins: Lea Park, Omar Haddad.');
  });

  it('opens the refusal with the first surface that is off, as the server words it', () => {
    expect(refusalSentence(chatgptOff, 'Acme', 'Ask an admin of Acme; the console lists them.')).toBe('ChatGPT is turned off for Acme. Ask an admin of Acme; the console lists them.');
    expect(refusalSentence(twoOff, 'Acme', 'Ask an admin of Acme; the console lists them.')).toBe('Claude connectors are turned off for Acme. Ask an admin of Acme; the console lists them.');
    expect(refusalSentence(allOn, 'Acme', 'Ask an admin of Acme; the console lists them.')).toBe('ChatGPT is turned off for Acme. Ask an admin of Acme; the console lists them.');
  });

  it('titles the preview by the first surface that is off, and by what would happen when every surface is on', () => {
    expect(previewTitle(chatgptOff)).toBe('What a member’s ChatGPT agent is told now');
    expect(previewTitle(twoOff)).toBe('What a member’s Claude agent is told now');
    expect(previewTitle(allOn)).toBe('If you turn off the ChatGPT app, a member’s agent is told');
  });

  it('warns whose company a name or a text reaches: the vendor of each surface that is off', () => {
    expect(warningLine('names', chatgptOff)).toBe('Their names reach the company that runs each refused agent: OpenAI while the ChatGPT app is off.');
    expect(warningLine('names', allOn)).toBe('Their names reach the company that runs any agent baton refuses, such as OpenAI if you turn off the ChatGPT app.');
    expect(warningLine('text', twoOff)).toBe('This text reaches the company that runs each refused agent: Anthropic while Claude connectors are off and OpenAI while the ChatGPT app is off. Name a team, a desk, a channel or a shared mailbox, not a person.');
    expect(warningLine('text', {...allOn, api_tokens: false})).toBe('This text reaches the company that runs each refused agent: whoever runs the agent while API and SDK tokens are off. Name a team, a desk, a channel or a shared mailbox, not a person.');
    expect(warningLine('text', allOn)).toBe('This text reaches the company that runs any agent baton refuses, such as OpenAI if you turn off the ChatGPT app. Name a team, a desk, a channel or a shared mailbox, not a person.');
  });

  it('refuses an empty contact, one over 200 characters, and one with a hidden, control or direction character', () => {
    expect(contactProblem('   ')).toBe('Write whom to ask, or choose another option.');
    expect(contactProblem('x'.repeat(212))).toBe('Shorten it to 200 characters; it has 212.');
    expect(contactProblem(`  ${'x'.repeat(200)}  `)).toBeNull();
    const hidden = 'This contact holds a hidden control or direction character, often pasted from a document. Retype it, or paste it as plain text.';
    for (const character of ['\u0007', '\u00ad', '\u200b', '\u200e', '\u2028', '\u202e', '\u2066', '\ufeff', '\ufe0f', '\u{e0041}', '\u{f0000}']) {
      expect(contactProblem(`the desk${character}help`), `U+${character.codePointAt(0)!.toString(16)}`).toBe(hidden);
    }
    // Other white space is refused at either end, as the server checks after it trims the spaces.
    expect(contactProblem('\u00a0the desk')).toBe(hidden);
    expect(contactProblem(' the desk ')).toBeNull();
    expect(contactProblem('the desk\u3000')).toBe(hidden);
    // Inside the text it is a character like any other, and markup is plain text (D604).
    expect(contactProblem('the IT\u00a0desk <b>now</b>')).toBeNull();
    expect(contactProblem('el servicio de ayuda 🛟')).toBeNull();
  });

  it('counts the characters the server counts: code points, not UTF-16 units', () => {
    expect(contactProblem('🛟'.repeat(200))).toBeNull();
    expect(contactProblem('🛟'.repeat(201))).toBe('Shorten it to 200 characters; it has 201.');
  });

  it('says in the reason dialog what the member is told, what leaves baton and who reads it', () => {
    expect(dialogLines({setting: 'text', text: 'the IT service desk.'}, 'Acme', admins, chatgptOff)).toEqual([
      'From now on, a member whose agent is refused is told: “Acme says whom to ask: the IT service desk.”',
      'This text reaches the company that runs each refused agent: OpenAI while the ChatGPT app is off.',
      'Every member of Acme reads it on My agents. Acme’s journal keeps it, with your name and your reason.',
    ]);
    expect(dialogLines({setting: 'admins', text: null}, 'Acme', admins, chatgptOff)).toEqual([
      'From now on, a member whose agent is refused is told: “Ask an admin of Acme to switch it on: Lea Park, Omar Haddad.”',
      'Their names reach the company that runs each refused agent: OpenAI while the ChatGPT app is off.',
      'Every member of Acme reads it on My agents. Acme’s journal keeps it, with your name and your reason.',
    ]);
    expect(dialogLines({setting: 'nobody', text: null}, 'Acme', admins, chatgptOff)).toEqual([
      'From now on, a member whose agent is refused is told that the console lists Acme’s admins. No name leaves baton.',
      'Every member of Acme reads it on My agents. Acme’s journal keeps it, with your name and your reason.',
    ]);
  });

  it('confirms a save in the words of what a refused agent now says', () => {
    expect(savedToast({setting: 'nobody', text: null}, 'Acme', admins)).toBe('Whom to ask saved. A refused agent now says the console lists Acme’s admins.');
    expect(savedToast({setting: 'admins', text: null}, 'Acme', admins)).toBe('Whom to ask saved. A refused agent now names Lea Park and Omar Haddad.');
    expect(savedToast({setting: 'text', text: 'the IT service desk, #baton-help in Slack'}, 'Acme', admins)).toBe('Whom to ask saved. A refused agent now says: ask the IT service desk, #baton-help in Slack.');
    expect(savedToast({setting: 'text', text: 'the IT service desk.'}, 'Acme', admins)).toBe('Whom to ask saved. A refused agent now says: ask the IT service desk.');
  });

  it('names a member’s admins under the sentence: at most three, then how many more; none for a contact', () => {
    expect(adminsLine({setting: 'nobody', text: null}, 'Acme', admins)).toBe('Acme’s admins are Lea Park and Omar Haddad.');
    expect(adminsLine({setting: 'admins', text: null}, 'Acme', ['Cara Lind', 'Lea Park', 'Omar Haddad', 'Raj Mehta', 'Ida Novak'])).toBe('Acme’s admins are Cara Lind, Lea Park, Omar Haddad and 2 more.');
    expect(adminsLine({setting: 'admins', text: null}, 'Acme', ['Lea Park'])).toBe('Acme’s admin is Lea Park.');
    expect(adminsLine({setting: 'text', text: 'the desk'}, 'Acme', admins)).toBeNull();
    expect(adminsLine({setting: 'nobody', text: null}, 'Acme', [])).toBeNull();
  });

  it('tells a member whom to ask in the banner of a surface that is off: the admins for the console and admins, the text for a contact (D568)', () => {
    expect(bannerWhom({setting: 'nobody', text: null}, 'Acme', admins)).toBe('Ask Lea Park or Omar Haddad, Acme’s admins, to turn them on.');
    expect(bannerWhom({setting: 'admins', text: null}, 'Acme', ['Lea Park'])).toBe('Ask Lea Park, Acme’s admin, to turn them on.');
    expect(bannerWhom({setting: 'admins', text: null}, 'Acme', ['Cara Lind', 'Lea Park', 'Omar Haddad', 'Raj Mehta'])).toBe('Ask Cara Lind, Lea Park or Omar Haddad, Acme’s admins, or another Acme admin, to turn them on.');
    expect(bannerWhom({setting: 'nobody', text: null}, 'Acme', [])).toBe('Ask an Acme admin to turn them on.');
    expect(bannerWhom({setting: 'text', text: 'the IT service desk.'}, 'Acme', admins)).toBe('Acme says whom to ask: the IT service desk.');
  });

  it('asks to turn it on for a surface named in the singular, such as the ChatGPT app', () => {
    expect(bannerWhom({setting: 'nobody', text: null}, 'Acme', admins, 'it')).toBe('Ask Lea Park or Omar Haddad, Acme’s admins, to turn it on.');
    expect(bannerWhom({setting: 'nobody', text: null}, 'Acme', [], 'it')).toBe('Ask an Acme admin to turn it on.');
  });
});
