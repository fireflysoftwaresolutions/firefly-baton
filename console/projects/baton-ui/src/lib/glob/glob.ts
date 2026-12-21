// Glob patterns of claims and policies, matched without a regular expression: `*` within a folder, `**` across
// folders, every other character literal. Time is proportional to the pattern's length times the text's, so no
// pattern can stall the page (a pattern turned into a regular expression can backtrack for minutes). No imports, so
// the end-to-end fixture server loads this file as it is.

/** Whether the whole text matches the glob pattern. */
export function globMatch(pattern: string, text: string): boolean {
  return globMatches(globTokens(pattern), text);
}

type GlobToken = {readonly kind: 'text'; readonly char: string} | {readonly kind: 'star'} | {readonly kind: 'globstar'};

function globTokens(pattern: string): GlobToken[] {
  const tokens: GlobToken[] = [];
  for (let index = 0; index < pattern.length; index++) {
    if (pattern[index] !== '*') tokens.push({kind: 'text', char: pattern[index]});
    else if (pattern[index + 1] === '*') {
      tokens.push({kind: 'globstar'});
      while (pattern[index + 1] === '*') index++;
    } else tokens.push({kind: 'star'});
  }
  return tokens;
}

/** Dynamic programming over the tokens, from the end: `next[j]` says whether the tokens after this one match text from j. */
function globMatches(tokens: readonly GlobToken[], text: string): boolean {
  let next = new Array<boolean>(text.length + 1).fill(false);
  next[text.length] = true;
  for (let i = tokens.length - 1; i >= 0; i--) {
    const token = tokens[i];
    const here = new Array<boolean>(text.length + 1).fill(false);
    for (let j = text.length; j >= 0; j--) {
      if (token.kind === 'text') here[j] = j < text.length && text[j] === token.char && next[j + 1];
      else if (token.kind === 'star') here[j] = next[j] || (j < text.length && text[j] !== '/' && here[j + 1]);
      else here[j] = next[j] || (j < text.length && here[j + 1]);
    }
    next = here;
  }
  return next[0];
}
