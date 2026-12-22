import {TestBed} from '@angular/core/testing';
import {describe, expect, it} from 'vitest';
import {Raci} from './raci';

describe('Raci', () => {
  it('names the role with its letter and word, in the border of its kind', () => {
    const fixture = TestBed.createComponent(Raci);
    fixture.componentRef.setInput('role', 'A');
    fixture.detectChanges();
    const chip = (fixture.nativeElement as HTMLElement).querySelector('.raci')!;
    expect(chip.getAttribute('data-role')).toBe('A');
    expect(chip.querySelector('b')?.textContent).toBe('A');
    // The letter is a visual shorthand: a screen reader hears the word once.
    expect(chip.querySelector('b')?.getAttribute('aria-hidden')).toBe('true');
    expect(chip.querySelector('span')?.textContent).toBe('Accountable');
  });
});
