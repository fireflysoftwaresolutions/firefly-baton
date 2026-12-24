import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {describe, expect, it} from 'vitest';
import {Raci} from './raci';

@Component({
  imports: [Raci],
  template: `<bt-raci kind="R" /><bt-raci kind="A" />`,
})
class Chips {}

describe('Raci', () => {
  it('names the role with its letter and word, in the border of its kind', () => {
    const fixture = TestBed.createComponent(Raci);
    fixture.componentRef.setInput('kind', 'A');
    fixture.detectChanges();
    const chip = (fixture.nativeElement as HTMLElement).querySelector('.raci')!;
    expect(chip.getAttribute('data-role')).toBe('A');
    expect(chip.querySelector('b')?.textContent).toBe('A');
    // The letter is a visual shorthand: a screen reader hears the word once.
    expect(chip.querySelector('b')?.getAttribute('aria-hidden')).toBe('true');
    expect(chip.querySelector('span')?.textContent).toBe('Answers for it');
  });

  it('writes no ARIA role on its own element, as a page uses it (WCAG 4.1.2)', () => {
    const fixture = TestBed.createComponent(Chips);
    fixture.detectChanges();
    const hosts = [...(fixture.nativeElement as HTMLElement).querySelectorAll('bt-raci')];
    expect(hosts.map((host) => host.getAttribute('role'))).toEqual([null, null]);
    expect(hosts.map((host) => host.textContent)).toEqual(['RDoes it', 'AAnswers for it']);
  });
});
