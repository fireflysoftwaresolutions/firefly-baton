import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations} from '../../../testing';
import {LiveAnnouncer} from '../live/live-announcer';
import {CopyValue} from './copy-value';

async function render(value: string, what: string) {
  const fixture = TestBed.createComponent(CopyValue);
  fixture.componentRef.setInput('value', value);
  fixture.componentRef.setInput('what', what);
  await fixture.whenStable();
  return {fixture, host: fixture.nativeElement as HTMLElement};
}

describe('CopyValue', () => {
  it('copies the value, names what it copied, and says so on the button for a moment', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => {
      writes.push(text);
    });
    const {fixture, host} = await render('baton-domain-verification=4Yq8m2Rk7Tz1Lw9Hc3Vb6Nd0Pf5Xs8Ja2Ge7Uo4Ki1', 'the record’s value');
    const button = host.querySelector('button')!;
    expect(button.getAttribute('aria-label')).toBe('Copy the record’s value');
    button.click();
    await fixture.whenStable();
    await Promise.resolve();
    expect(writes).toEqual(['baton-domain-verification=4Yq8m2Rk7Tz1Lw9Hc3Vb6Nd0Pf5Xs8Ja2Ge7Uo4Ki1']);
    expect(button.textContent?.trim()).toBe('Copied');
    expect(TestBed.inject(LiveAnnouncer).message()).toBe('Copied the record’s value.');
    await expectNoAxeViolations(host);
  });

  it('tells the reader when the browser refuses to copy', async () => {
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'));
    const {fixture, host} = await render('https://baton.acme.example/auth/callback', 'the redirect address');
    host.querySelector('button')!.click();
    await fixture.whenStable();
    await Promise.resolve();
    expect(TestBed.inject(LiveAnnouncer).message()).toBe('Copying did not work here. Select the redirect address and copy it.');
    expect(host.querySelector('button')!.textContent?.trim()).toBe('Copy');
  });

});
