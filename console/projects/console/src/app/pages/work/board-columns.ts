const KEY = 'baton.work.columns';

/**
 * The columns a person shows on a board, remembered in this browser per person and project (D165), so the board
 * opens as they left it. Only state names are kept: no token and no personal data.
 */
function keyOf(person: string, scope: string): string {
  return `${KEY}.${person}.${scope}`;
}

export function rememberedColumns(person: string | null, scope: string | null): string | null {
  if (!person || !scope) return null;
  try {
    return localStorage.getItem(keyOf(person, scope));
  } catch {
    return null;
  }
}

export function rememberColumns(person: string | null, scope: string | null, columns: string | null): void {
  if (!person || !scope) return;
  try {
    if (columns === null) localStorage.removeItem(keyOf(person, scope));
    else localStorage.setItem(keyOf(person, scope), columns);
  } catch {
    // Storage can be off (private windows, policies): the address still carries the columns.
  }
}
