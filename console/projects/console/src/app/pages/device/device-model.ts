/** A user code as the terminal shows it: 8 letters, case-insensitive, the hyphen optional → "WDJB-MJHT". */
export function normalizeCode(input: string): string | null {
  const letters = input.toUpperCase().replace(/[^A-Z0-9]/g, '');
  if (letters.length !== 8) return null;
  return `${letters.slice(0, 4)}-${letters.slice(4)}`;
}

/** The code read letter by letter by screen readers: "W D J B, M J H T". */
export function spokenCode(code: string): string {
  return code
    .split('-')
    .map((part) => part.split('').join(' '))
    .join(', ');
}

/** "macos" "15" "arm64" → "macOS 15 on arm64"; the server sends one platform string. */
export function platformWords(platform: string): string {
  const names: Record<string, string> = {macos: 'macOS', windows: 'Windows', linux: 'Linux'};
  return platform.replace(/^(macos|windows|linux)/i, (name) => names[name.toLowerCase()] ?? name);
}
