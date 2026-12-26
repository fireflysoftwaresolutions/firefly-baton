import {DOCUMENT} from '@angular/common';
import {TestBed} from '@angular/core/testing';
import {Preferences} from './preferences';

/** A page head as index.html writes it: the browser bar's color for each scheme, the page's paper and its charcoal. */
function page(): Document {
  const document = window.document.implementation.createHTMLDocument('baton');
  for (const [color, scheme] of [
    ['#f3f1eb', 'light'],
    ['#10110f', 'dark'],
  ]) {
    const meta = document.createElement('meta');
    meta.name = 'theme-color';
    meta.content = color;
    meta.media = `(prefers-color-scheme: ${scheme})`;
    document.head.append(meta);
  }
  return document;
}

const bar = (document: Document) => [...document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')].map((meta) => [meta.media, meta.content]);

describe('Preferences', () => {
  afterEach(() => localStorage.removeItem('baton.theme'));

  it('colors the phone’s browser bar as the theme chosen in the console, whatever the device’s scheme, and as each scheme on System', () => {
    const document = page();
    TestBed.configureTestingModule({providers: [{provide: DOCUMENT, useValue: document}]});
    const preferences = TestBed.inject(Preferences);
    TestBed.tick();
    expect(bar(document)).toEqual([
      ['(prefers-color-scheme: light)', '#f3f1eb'],
      ['(prefers-color-scheme: dark)', '#10110f'],
    ]);

    preferences.theme.set('dark');
    TestBed.tick();
    expect(document.documentElement.dataset['theme']).toBe('dark');
    expect(bar(document)).toEqual([
      ['(prefers-color-scheme: light)', '#10110f'],
      ['(prefers-color-scheme: dark)', '#10110f'],
    ]);

    preferences.theme.set('light');
    TestBed.tick();
    expect(bar(document)).toEqual([
      ['(prefers-color-scheme: light)', '#f3f1eb'],
      ['(prefers-color-scheme: dark)', '#f3f1eb'],
    ]);

    preferences.theme.set('system');
    TestBed.tick();
    expect(bar(document)).toEqual([
      ['(prefers-color-scheme: light)', '#f3f1eb'],
      ['(prefers-color-scheme: dark)', '#10110f'],
    ]);
  });

  it('colors the browser bar with the theme this browser remembers from the first paint of the console', () => {
    localStorage.setItem('baton.theme', 'dark');
    const document = page();
    TestBed.configureTestingModule({providers: [{provide: DOCUMENT, useValue: document}]});
    TestBed.inject(Preferences);
    TestBed.tick();
    expect(bar(document).map(([, color]) => color)).toEqual(['#10110f', '#10110f']);
  });
});
