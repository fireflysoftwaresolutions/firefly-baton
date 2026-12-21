import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Project policy', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same policy.');

  test('reviews a change with its reach and saves it with a reason', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/policy');
    await expect(page.locator('.answer')).toHaveText('Payments warns on conflicts (advise). Claims last 10 minutes and renew with heartbeats.');
    await expectAccessible(page);
    await page.getByLabel('Enforce: a conflict stops the edit or the commit.').check();
    await expect(page.getByText('Unsaved: was Advise')).toBeVisible();
    const bar = page.locator('.unsaved-bar');
    await expect(bar).toContainText('1 unsaved change. Enforcement: advise to enforce. Nothing changes for Payments until you save it with a reason.');
    await bar.getByRole('button', {name: 'Review 1 change'}).click();
    const dialog = page.getByRole('dialog', {name: 'Save the policy of Payments?'});
    await expect(dialog).toContainText('This affects 4 people and 6 live sessions in Payments.');
    await expect(dialog.locator('.consequences')).toContainText('Agents in Payments will be stopped, not warned, when they edit a path someone else holds.');
    await expect(dialog.locator('.consequences')).toContainText('Cara Lind’s cloud session has no runner identity, so it still only warns.');
    await expect(dialog.locator('.consequences')).toContainText('Chat sessions edit no files.');
    await dialog.getByLabel('Reason (kept in the project journal)').fill('Refund work needs hard stops on src/api.');
    await dialog.getByRole('button', {name: 'Save policy'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Policy saved as version 7.'})).toBeVisible();
    await expect(page.locator('.answer')).toHaveText('Payments stops edits on conflicts (enforce). Claims last 10 minutes and renew with heartbeats.');
    if (!isMobile) await expect(page.getByText('Set for Payments').first()).toBeVisible();
  });

  test('asks for a fresh sign-in before it saves, keeping the reason', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/p/acme/payments/policy');
    await page.getByLabel('Enforce: a conflict stops the edit or the commit.').check();
    await page.locator('.unsaved-bar').getByRole('button', {name: 'Review 1 change'}).click();
    const dialog = page.getByRole('dialog', {name: 'Save the policy of Payments?'});
    await dialog.getByLabel('Reason (kept in the project journal)').fill('Refund work needs hard stops on src/api.');
    await dialog.getByRole('button', {name: 'Save policy'}).click();
    const popup = page.waitForEvent('popup');
    await dialog.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await expect(dialog.getByRole('status')).toContainText('Your reason is kept; check it and save when ready.');
    await expect(dialog.getByLabel('Reason (kept in the project journal)')).toHaveValue('Refund work needs hard stops on src/api.');
    await dialog.getByRole('button', {name: 'Save policy'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Policy saved as version 7.'})).toBeVisible();
  });

  test('says when a number is out of range and refuses to review it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/policy');
    const lease = page.getByLabel('Lease time');
    await lease.fill('90');
    await lease.blur();
    await expect(page.getByText('Lease time is 2 to 60 minutes.')).toBeVisible();
    await expect(page.locator('.unsaved-bar').getByRole('button')).toBeDisabled();
  });

  test('shows what someone else saved meanwhile and keeps the reader’s edits on it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/policy');
    await page.getByLabel('Lease time').fill('15');
    await page.getByRole('button', {name: 'Review 1 change'}).first().click();
    // Someone else saves version 7 first.
    const other = await page.request.put('/v1/projects/prj_payments/policy', {
      headers: {'If-Match': '"6"', 'X-Baton-CSRF': 'csrf-fixture', 'Idempotency-Key': 'other-1'},
      data: {document: {enforcement: 'enforce'}, base_version: 6, reason: 'Hard stops during the release.'},
    });
    expect(other.ok()).toBe(true);
    const dialog = page.getByRole('dialog', {name: 'Save the policy of Payments?'});
    await dialog.getByLabel('Reason (kept in the project journal)').fill('Longer leases for slow test runs.');
    await dialog.getByRole('button', {name: 'Save policy'}).click();
    const banner = page.getByRole('alert').filter({hasText: 'saved version 7 while you were editing'});
    await expect(banner).toContainText('Lea Park saved version 7 while you were editing. Review Lea’s changes, then apply yours again.');
    await expect(banner).toContainText('Enforcement: advise to enforce');
    await banner.getByRole('button', {name: 'Load version 7 and keep my edits'}).click();
    await expect(page.getByLabel('Lease time')).toHaveValue('15');
    await expect(page.getByLabel('Enforce: a conflict stops the edit or the commit.')).toBeChecked();
  });

  test('is read-only, with the reason, for someone who cannot change it', async ({page, world}) => {
    await world('full', 'ana');
    await signIn(page, '/p/acme/payments/policy');
    await expect(page.getByText('Only maintainers of Payments and organization admins can change its policy.')).toBeVisible();
    await expect(page.getByLabel('Lease time')).toBeDisabled();
    await expect(page.getByRole('button', {name: /Review/})).toHaveCount(0);
  });
});
