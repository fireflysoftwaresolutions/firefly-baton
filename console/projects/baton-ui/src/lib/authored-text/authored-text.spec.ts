import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {ana, expectNoAxeViolations, visibleText} from '../../../testing';
import type {AuthoredText as AuthoredTextRecord} from '../api';
import {provideFixedClock} from '../time/clock';
import {AuthoredTextBlock} from './authored-text';

@Component({
  imports: [AuthoredTextBlock],
  template: `<div style="width: 400px"><bt-authored-text [text]="text()" at="2026-12-21T09:02:00Z" caption="Reason" /></div>`,
})
class Host {
  readonly text = signal<AuthoredTextRecord>({text: 'refund refactor', author: ana});
}

describe('AuthoredText', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))}));

  it('quotes the text under its author and time', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    expect(visibleText(fixture.nativeElement.querySelector('figcaption'))).toBe('Reason · Ana Ruiz wrote at 10:02');
    expect(fixture.nativeElement.querySelector('blockquote').getAttribute('dir')).toBe('auto');
  });

  it('renders markup and links as plain text, never as elements', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.text.set({text: '<img src=x onerror=alert(1)> see https://evil.example <b>now</b>', author: ana});
    await fixture.whenStable();
    const quote: HTMLElement = fixture.nativeElement.querySelector('blockquote');
    expect(quote.children.length).toBe(0);
    expect(quote.textContent).toBe('<img src=x onerror=alert(1)> see https://evil.example <b>now</b>');
  });

  it('keeps line breaks and folds text longer than 6 lines behind Show all', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.text.set({text: Array.from({length: 12}, (_, i) => `Line ${i + 1}`).join('\n'), author: ana});
    await fixture.whenStable();
    await fixture.whenStable();
    const quote: HTMLElement = fixture.nativeElement.querySelector('blockquote');
    const toggle: HTMLButtonElement = fixture.nativeElement.querySelector('button');
    expect(toggle.textContent?.trim()).toBe('Show all');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    const foldedHeight = quote.clientHeight;
    toggle.click();
    await fixture.whenStable();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(toggle.textContent?.trim()).toBe('Show less');
    expect(quote.clientHeight).toBeGreaterThan(foldedHeight * 1.5);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('offers no fold for short text', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    await fixture.whenStable();
    expect(fixture.nativeElement.querySelector('button')).toBeNull();
  });
});
