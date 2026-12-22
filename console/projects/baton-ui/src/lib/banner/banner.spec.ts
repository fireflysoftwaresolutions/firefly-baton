import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations, visibleText} from '../../../testing';
import {Banner} from './banner';

@Component({
  imports: [Banner],
  template: `
    <bt-banner [tone]="tone()" heading="baton could not load the board." [live]="live()">
      Your agents keep working; the board retries in 10 seconds.
      <button actions class="btn" type="button">Retry now</button>
    </bt-banner>
  `,
})
class Host {
  readonly tone = signal<'danger' | 'warning' | 'info' | 'success'>('danger');
  readonly live = signal<'alert' | 'status' | 'none'>('alert');
}

describe('Banner', () => {
  it('says what failed and what to do, with its action, as an alert', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const banner: HTMLElement = fixture.nativeElement.querySelector('.banner');
    expect(banner.getAttribute('role')).toBe('alert');
    expect(visibleText(banner)).toBe('baton could not load the board. Your agents keep working; the board retries in 10 seconds. Retry now');
    expect(getComputedStyle(banner).color).toBe('rgb(163, 51, 37)');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('stays quiet when asked and draws the warning tone', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.live.set('none');
    fixture.componentInstance.tone.set('warning');
    await fixture.whenStable();
    const banner: HTMLElement = fixture.nativeElement.querySelector('.banner');
    expect(banner.hasAttribute('role')).toBe(false);
    expect(getComputedStyle(banner).color).toBe('rgb(122, 90, 0)');
  });

  it('confirms what holds in the success tone, with its check', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.tone.set('success');
    await fixture.whenStable();
    const banner: HTMLElement = fixture.nativeElement.querySelector('.banner');
    expect(getComputedStyle(banner).color).toBe('rgb(59, 106, 50)');
  });
});
