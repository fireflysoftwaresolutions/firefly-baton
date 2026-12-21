import {DOCUMENT} from '@angular/common';
import {Injectable, effect, inject, signal} from '@angular/core';

export type ThemeChoice = 'light' | 'dark' | 'system';

const THEME = 'baton.theme';
const SHORTCUTS = 'baton.shortcuts';
const PROJECT = 'baton.project';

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
 * Choices the console remembers per browser: the theme, character shortcuts on or off, and the last project.
 * None of them is a token or personal data (C-FE-06).
 */
@Injectable({providedIn: 'root'})
export class Preferences {
  private readonly document = inject(DOCUMENT);
  readonly theme = signal<ThemeChoice>((read(THEME) as ThemeChoice | null) ?? 'system');
  readonly shortcuts = signal(read(SHORTCUTS) !== 'off');
  readonly lastProject = signal<string | null>(read(PROJECT));

  constructor() {
    effect(() => {
      const theme = this.theme();
      const root = this.document.documentElement;
      if (theme === 'system') delete root.dataset['theme'];
      else root.dataset['theme'] = theme;
      write(THEME, theme === 'system' ? null : theme);
    });
    effect(() => write(SHORTCUTS, this.shortcuts() ? null : 'off'));
    effect(() => write(PROJECT, this.lastProject()));
  }
}
