// Small pieces of English the console builds sentences from.

/** "Ana Ruiz" → "Ana". */
export function firstName(displayName: string): string {
  return displayName.trim().split(/\s+/)[0] ?? displayName;
}

/** "Ana Ruiz" → "Ana Ruiz’s"; "James" → "James’". */
export function possessive(name: string): string {
  return name.endsWith('s') ? `${name}’` : `${name}’s`;
}

/** 1 → "1st", 2 → "2nd", 11 → "11th", 22 → "22nd". */
export function ordinal(position: number): string {
  const tens = position % 100;
  if (tens >= 11 && tens <= 13) return `${position}th`;
  switch (position % 10) {
    case 1:
      return `${position}st`;
    case 2:
      return `${position}nd`;
    case 3:
      return `${position}rd`;
    default:
      return `${position}th`;
  }
}

/** "1 session", "2 sessions"; the plural form defaults to adding "s". */
export function count(amount: number, singular: string, plural = `${singular}s`): string {
  return `${amount.toLocaleString('en-US')} ${amount === 1 ? singular : plural}`;
}

/** "Ana", "Ana and Ben", "Ana, Ben and Lea". */
export function listOf(names: readonly string[]): string {
  if (names.length <= 1) return names[0] ?? '';
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

/** First letter upper case: "exclusive" → "Exclusive". */
export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** A team as people name it, with the word team once: "Payments team", "Steam team", "Platform Team" as written. */
export function teamName(name: string): string {
  return /\bteam$/i.test(name) ? name : `${name} team`;
}
