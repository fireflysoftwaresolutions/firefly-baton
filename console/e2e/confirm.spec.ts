import {APPROVED, ANAS, DECLINED, EXPIRED, PENDING, USED, VERDICT} from './fixtures/worlds/confirmations.ts';
import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Confirm a request of the device CLI', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same confirmations.');

  test('shows baton’s summary of the request and who asks, and approves it by keyboard', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, `/confirm/${PENDING}`);
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Approve this change?');
    await expect(page.locator('.confirm-summary')).toHaveText(/^Apply the distribution of EU fee launch plan to 2 steps: Ana Ruiz becomes responsible/);
    await expect(page.locator('.facts')).toContainText('Lea Park · baton CLI on lea-mbp');
    await expect(page.locator('.facts')).toContainText('10:46, in 4 min');
    await expect(page.locator('main .gate-card .actions button')).toHaveText(['Decline', 'Approve']);
    await expectAccessible(page);
    const decline = page.getByRole('button', {name: 'Decline'});
    const approve = page.getByRole('button', {name: 'Approve'});
    await decline.focus();
    await page.keyboard.press('Tab');
    await expect(approve).toBeFocused();
    const approval = page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith(`/v1/auth/confirmations/${PENDING}:approve`));
    await page.keyboard.press('Enter');
    expect((await approval).headers()['x-baton-csrf']).toBe('csrf-fixture');
    const done = page.getByRole('heading', {level: 1});
    await expect(done).toHaveText('Change approved');
    await expect(done).toBeFocused();
    await expect(page.getByText('Go back to your terminal: it makes the change now. You can close this tab.')).toBeVisible();
    await expect(page.getByRole('button', {name: 'Approve'})).toHaveCount(0);
    expect(consoleErrors).toEqual([]);
  });

  test('asks to confirm a verdict a device asks for as a verdict, never as approving a rejection (M1824)', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `/confirm/${VERDICT}`);
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Give this verdict as you?');
    await expect(page.locator('.facts')).toContainText('Reject a result');
    await expect(page.locator('main .gate-card .actions button')).toHaveText(['Decline', 'Confirm']);
    await page.getByRole('button', {name: 'Confirm'}).click();
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Verdict confirmed');
  });

  test('declines in one click and points to Devices', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `/confirm/${PENDING}`);
    await page.getByRole('button', {name: 'Decline'}).click();
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Change declined');
    await expect(page.getByText('Nothing changed, and your terminal stops waiting.')).toBeVisible();
    await page.getByRole('link', {name: 'Open My agents'}).click();
    await page.waitForURL((url) => url.pathname === '/my-agents');
  });

  test('shows a request that is no longer pending, or not the reader’s, with no action on it', async ({page, world}) => {
    await world('full', 'lea');
    const seen: Record<string, string> = {
      [EXPIRED]: 'This request ran out',
      [USED]: 'This change was already made',
      [DECLINED]: 'Change declined',
      [APPROVED]: 'Change approved',
      // Ana's terminal asked Ana, so Lea's console finds nothing (404).
      [ANAS]: 'No request waits here',
    };
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    for (const [id, heading] of Object.entries(seen)) {
      await page.goto(`/confirm/${id}`);
      await expect(page.getByRole('heading', {level: 1})).toHaveText(heading);
      await expect(page.getByRole('button', {name: /^(Approve|Decline)$/})).toHaveCount(0);
    }
  });

  test('refuses an approval sent without the console session’s CSRF header', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const refused = await page.request.post(`/v1/auth/confirmations/${PENDING}:approve`, {headers: {'Idempotency-Key': 'confirm-without-csrf'}});
    expect(refused.status()).toBe(403);
    await page.goto(`/confirm/${PENDING}`);
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Approve this change?');
  });

  test('says baton did not answer when the request cannot be read, with Try again', async ({page, world}) => {
    await world('error', 'lea');
    await signIn(page, `/confirm/${PENDING}`);
    await expect(page.locator('bt-banner')).toContainText('baton could not read this request');
    await expect(page.getByRole('button', {name: 'Try again'})).toBeVisible();
  });
});
