import {TestBed} from '@angular/core/testing';
import {answer, consoleProviders, me} from '../../testing/console-testing';
import {Preferences} from './preferences';
import {ConsoleSession} from './session';

describe('browser storage (C-FE-06)', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it('keeps no token or personal data after sign-in: only the theme, shortcuts and last project', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const session = TestBed.inject(ConsoleSession);
    const loading = session.load();
    answer('/v1/me', me());
    await loading;
    const preferences = TestBed.inject(Preferences);
    preferences.theme.set('dark');
    preferences.shortcuts.set(false);
    preferences.lastProject.set('acme/payments');
    TestBed.tick();
    const stored = Object.fromEntries(Object.keys(localStorage).map((key) => [key, localStorage.getItem(key)]));
    expect(stored).toEqual({'baton.theme': 'dark', 'baton.shortcuts': 'off', 'baton.project': 'acme/payments'});
    expect(sessionStorage.length).toBe(0);
    const everything = JSON.stringify(stored);
    expect(everything).not.toContain('csrf-test');
    expect(everything).not.toContain('Lea Park');
    expect(everything).not.toContain('mbr_lea');
    expect(document.cookie).not.toContain('csrf');
  });
});
