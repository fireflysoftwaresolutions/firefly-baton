import {DOCUMENT} from '@angular/common';
import {Injectable, effect, inject, signal} from '@angular/core';

export type ThemeChoice = 'light' | 'dark' | 'system';

const THEME = 'baton.theme';
const SHORTCUTS = 'baton.shortcuts';
const PROJECT = 'baton.project';
const PLACE = 'baton.place';
/** Whose place this browser remembers: the organization and the member, "org_acme/mbr_lea". */
const OWNER = 'baton.place-owner';
/** The project names the place block paints first (Projects). */
export const PLACE_NAMES = 'baton.place-names';

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // Storage can be off (private windows, policies): the choice then lasts for this page only.
  }
}

/**
 * Choices the console remembers per browser: the theme, character shortcuts on or off, the last project and the last
 * place (a project key, `all` or `org`).
 * None of them is a token or personal data (C-FE-06).
 */
@Injectable({providedIn: 'root'})
export class Preferences {
  private readonly document = inject(DOCUMENT);
  readonly theme = signal<ThemeChoice>((read(THEME) as ThemeChoice | null) ?? 'system');
  readonly shortcuts = signal(read(SHORTCUTS) !== 'off');
  readonly lastProject = signal<string | null>(read(PROJECT));
  readonly lastPlace = signal<string | null>(read(PLACE));

  /**
   * The remembered place belongs to one reader of one organization: another member, or the same person in
   * another organization, starts without it. Returns true when it forgot what someone else left.
   */
  claimPlace(owner: string): boolean {
    const previous = read(OWNER);
    write(OWNER, owner);
    if (previous === owner) return false;
    this.forgetPlace();
    write(OWNER, owner);
    return true;
  }

  /** Signing out forgets where the reader was and the project names this browser kept. */
  forgetPlace(): void {
    this.lastProject.set(null);
    this.lastPlace.set(null);
    write(PROJECT, null);
    write(PLACE, null);
    write(PLACE_NAMES, null);
    write(OWNER, null);
  }

  /**
   * The phone's browser bar, as index.html colors it for each scheme: the page's paper in light, its charcoal in dark.
   * A theme chosen here colors the bar for every scheme of the device; System gives each its own color back.
   */
  private readonly bar = [...this.document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')].map((meta) => ({
    meta,
    color: meta.content,
    scheme: /prefers-color-scheme:\s*dark/.test(meta.media) ? 'dark' : /prefers-color-scheme:\s*light/.test(meta.media) ? 'light' : null,
  }));

  constructor() {
    effect(() => {
      const theme = this.theme();
      const root = this.document.documentElement;
      if (theme === 'system') delete root.dataset['theme'];
      else root.dataset['theme'] = theme;
      const chosen = theme === 'system' ? null : this.bar.find((one) => one.scheme === theme)?.color;
      for (const one of this.bar) one.meta.content = chosen ?? one.color;
      write(THEME, theme === 'system' ? null : theme);
    });
    effect(() => write(SHORTCUTS, this.shortcuts() ? null : 'off'));
    effect(() => write(PROJECT, this.lastProject()));
    effect(() => write(PLACE, this.lastPlace()));
  }
}
