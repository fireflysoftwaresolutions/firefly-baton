import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {describe, expect, it} from 'vitest';
import {Meter} from './meter';

@Component({
  imports: [Meter],
  template: `<bt-meter [done]="done()" [total]="total()" [showWords]="showWords()" />`,
})
class Host {
  readonly done = signal(6);
  readonly total = signal(11);
  readonly showWords = signal(true);
}

describe('Meter', () => {
  it('shows progress as a bar with its words, named for screen readers', () => {
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('[role="img"]')?.getAttribute('aria-label')).toBe('6 of 11 items done');
    expect(element.querySelector('.says')?.textContent?.trim()).toBe('6 of 11 done');
    expect((element.querySelector('.bar > span') as HTMLElement).style.width).toBe('55%');
  });

  it('draws the bar alone where its words are already said beside it, still named for screen readers', () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.showWords.set(false);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.says')).toBeNull();
    expect(element.querySelector('[role="img"]')?.getAttribute('aria-label')).toBe('6 of 11 items done');
  });

  it('draws an empty bar when nothing counts yet', () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.done.set(0);
    fixture.componentInstance.total.set(0);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    expect((element.querySelector('.bar > span') as HTMLElement).style.width).toBe('0%');
    expect(element.querySelector('.says')?.textContent?.trim()).toBe('No items yet');
  });
});
