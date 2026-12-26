import {TestBed} from '@angular/core/testing';
import type {Problem} from '../api';
import {expectNoAxeViolations} from '../../../testing';
import {LiveAnnouncer} from '../live/live-announcer';
import {CopyDetails, type FailureDetails} from './copy-details';

const AT = new Date('2026-12-21T09:42:00Z');

const problem = (slug: string, extra: Partial<Problem> = {}): Problem => ({
  type: `https://baton.firefly.dev/problems/${slug}`,
  title: slug,
  status: 500,
  ...extra,
});

async function render(failure: FailureDetails | null) {
  const fixture = TestBed.createComponent(CopyDetails);
  fixture.componentRef.setInput('failure', failure);
  await fixture.whenStable();
  return {fixture, host: fixture.nativeElement as HTMLElement};
}

async function press(fixture: Awaited<ReturnType<typeof render>>['fixture'], button: HTMLButtonElement) {
  button.click();
  await fixture.whenStable();
  await Promise.resolve();
  fixture.detectChanges();
}

describe('CopyDetails', () => {
  it('copies the type, status, time and request id of a problem the console has no sentence for, and nothing else', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => {
      writes.push(text);
    });
    // The body's detail and an extension member carry what must never reach the clipboard.
    const failure = {problem: problem('import-chain-broken', {detail: 'Bearer bt_dev_4Yq8m2Rk7Tz1', instance: '/v1/imports/imp_1?token=bt_dev_4Yq8m2Rk7Tz1'}), requestId: 'req_01jfb0q4z6x8', at: AT};
    const {fixture, host} = await render(failure);
    const button = host.querySelector('button')!;
    expect(button.textContent?.trim()).toBe('Copy details');
    await press(fixture, button);
    expect(writes).toEqual(['type: import-chain-broken\nstatus: 500\ntime: 2026-12-21T09:42:00.000Z\nrequest: req_01jfb0q4z6x8']);
    expect(button.textContent?.trim()).toBe('Copied');
    expect(TestBed.inject(LiveAnnouncer).message()).toBe('Copied the details for your admin.');
    await expectNoAxeViolations(host);
  });

  it('offers nothing for a problem the console has its own sentence for', async () => {
    const {host} = await render({problem: problem('unavailable', {status: 503}), requestId: 'req_1', at: AT});
    expect(host.querySelector('button')).toBeNull();
    expect(host.textContent?.trim()).toBe('');
  });

  it('offers nothing when baton did not answer, since there is no type or request to copy', async () => {
    const {host} = await render({problem: null, requestId: null, at: AT});
    expect(host.querySelector('button')).toBeNull();
    const none = await render(null);
    expect(none.host.querySelector('button')).toBeNull();
  });

  it('shows the details to select when the browser refuses to copy', async () => {
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'));
    const {fixture, host} = await render({problem: problem('import-chain-broken'), requestId: 'req_2', at: AT});
    await press(fixture, host.querySelector('button')!);
    expect(TestBed.inject(LiveAnnouncer).message()).toBe('Copying did not work here. Select the details and copy them.');
    expect(host.querySelector('.details')?.textContent).toBe('type: import-chain-broken\nstatus: 500\ntime: 2026-12-21T09:42:00.000Z\nrequest: req_2');
    await expectNoAxeViolations(host);
  });
});
