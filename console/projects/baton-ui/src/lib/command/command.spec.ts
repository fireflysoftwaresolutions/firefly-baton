import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations} from '../../../testing';
import {LiveAnnouncer} from '../live/live-announcer';
import {Command} from './command';

describe('Command', () => {
  it('copies the command, says so, and announces it', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => {
      writes.push(text);
    });
    const fixture = TestBed.createComponent(Command);
    fixture.componentRef.setInput('command', 'baton hooks install');
    await fixture.whenStable();
    const button: HTMLButtonElement = fixture.nativeElement.querySelector('button');
    await fixture.componentInstance.copy();
    await fixture.whenStable();
    await Promise.resolve();
    expect(writes).toEqual(['baton hooks install']);
    expect(button.textContent?.trim()).toBe('Copied');
    expect(TestBed.inject(LiveAnnouncer).message()).toBe('Copied. Run it in your terminal.');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('tells the reader when the browser refuses to copy', async () => {
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'));
    const fixture = TestBed.createComponent(Command);
    fixture.componentRef.setInput('command', 'baton login');
    await fixture.whenStable();
    await fixture.componentInstance.copy();
    await Promise.resolve();
    expect(TestBed.inject(LiveAnnouncer).message()).toBe('Copying did not work here. Select the command and copy it.');
    expect(fixture.nativeElement.querySelector('button').textContent.trim()).toBe('Copy');
  });

  it('wraps a long command between its words, never inside an id', async () => {
    const fixture = TestBed.createComponent(Command);
    fixture.componentRef.setInput('command', 'baton task edit T-ihu5cyodam75');
    const host: HTMLElement = fixture.nativeElement;
    host.style.display = 'block';
    host.style.width = '200px';
    await fixture.whenStable();
    const code = host.querySelector('code')!;
    expect(code.textContent).toBe('baton task edit T-ihu5cyodam75');
    const id = [...host.querySelectorAll('.word')].find((word) => word.textContent === 'T-ihu5cyodam75')!;
    expect(id.getClientRects().length).toBe(1);
  });
});
