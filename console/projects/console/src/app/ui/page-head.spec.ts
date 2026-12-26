import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {page} from 'vitest/browser';
import {consoleProviders} from '../../testing/console-testing';
import {PageHead} from './page-head';

@Component({
  imports: [PageHead],
  template: `<div style="width:358px"><bt-page-head heading="Project settings" [answer]="answer()" [busy]="busy()" [phoneLines]="2" /></div>`,
})
class Host {
  readonly answer = signal('Loading lessons…');
  readonly busy = signal(true);
}

describe('PageHead', () => {
  afterEach(async () => page.viewport(1440, 900));

  it('keeps the lines a page asks for on a phone from the first paint, so the loaded answer moves nothing', async () => {
    await page.viewport(390, 844);
    TestBed.configureTestingModule({providers: consoleProviders()});
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const context = () => (fixture.nativeElement as HTMLElement).querySelector('.answer')!.getBoundingClientRect().height;
    const loading = context();
    fixture.componentInstance.answer.set('2,403 lessons wait for confirmation; 2,400 came from the import');
    fixture.componentInstance.busy.set(false);
    await fixture.whenStable();
    expect(context()).toBe(loading);
    expect(loading).toBeGreaterThan(30);
  });

  it('takes one line at 1440 px, where the answer fits on one', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    // The page's width at 1440 px, beside the sidebar and inside the page margins.
    (fixture.nativeElement as HTMLElement).querySelector('div')!.style.width = '1136px';
    await fixture.whenStable();
    expect((fixture.nativeElement as HTMLElement).querySelector('.answer')!.getBoundingClientRect().height).toBeLessThan(30);
  });
});
