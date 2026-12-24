import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {provideRouter} from '@angular/router';
import {PageTabs, type PageTab} from './page-tabs';

const tabs: PageTab[] = ['General', 'Members', 'Sources', 'Policy', 'Agent lessons'].map((label) => ({key: label, label, link: ['/', label]}));

@Component({
  imports: [PageTabs],
  template: `<div style="width:200px"><bt-page-tabs label="Project settings" [tabs]="tabs" [current]="current()" /></div>`,
})
class Host {
  readonly tabs = tabs;
  readonly current = signal('Agent lessons');
}

describe('PageTabs', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: [provideRouter([])]}));

  it('scrolls the current tab into view when the tabs are wider than their strip, so the page says where the reader is', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    await new Promise((resolve) => requestAnimationFrame(resolve));
    const element: HTMLElement = fixture.nativeElement;
    const strip = element.querySelector('nav')!.getBoundingClientRect();
    const current = element.querySelector('[aria-current="page"]')!.getBoundingClientRect();
    expect(current.left).toBeGreaterThanOrEqual(strip.left);
    expect(current.right).toBeLessThanOrEqual(strip.right);
    // The tab changes: the new current one comes into view too.
    fixture.componentInstance.current.set('General');
    await fixture.whenStable();
    await new Promise((resolve) => requestAnimationFrame(resolve));
    const first = element.querySelector('[aria-current="page"]')!.getBoundingClientRect();
    expect(first.left).toBeGreaterThanOrEqual(element.querySelector('nav')!.getBoundingClientRect().left);
  });
});
