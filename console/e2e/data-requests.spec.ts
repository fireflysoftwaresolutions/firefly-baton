import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Data requests', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same requests.');

  test('downloads the copy once and says baton deleted it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/data-requests');
    await expect(page.locator('.answer')).toHaveText(/^Your copy is ready\. Download it once before .+; then baton deletes it\.$/);
    await expectAccessible(page);
    const download = page.waitForEvent('download');
    await page.getByRole('button', {name: 'Download once'}).click();
    expect((await download).suggestedFilename()).toMatch(/^baton-data-acme-\d{4}-\d{2}-\d{2}\.json$/);
    await expect(page.locator('.answer')).toHaveText(/^Downloaded .+\. baton deleted its copy; ask for a new one any time\.$/);
    await expect(page.getByRole('button', {name: 'Ask for a new copy'})).toBeVisible();
  });

  test('approves an erasure only after a fresh sign-in, keeping the reason', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow is the same on a phone; it runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/data-requests');
    await page.getByRole('button', {name: 'Refuse…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Refuse the erasure for Cara Lind?'});
    await dialog.getByLabel('Reason (shown to Cara Lind)').fill('A legal hold applies to the ledger records for now.');
    await dialog.getByRole('button', {name: 'Refuse erasure'}).click();
    const panel = dialog.getByRole('region', {name: 'Sign in again to confirm it is you'});
    await expect(panel).toContainText('Your last sign-in was at 08:10; this needs one from the last 15 minutes.');
    const popup = page.waitForEvent('popup');
    await panel.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await expect(dialog.getByRole('status')).toContainText('Your reason is kept; check it and refuse when ready.');
    await expect(dialog.getByLabel('Reason (shown to Cara Lind)')).toHaveValue('A legal hold applies to the ledger records for now.');
    await dialog.getByRole('button', {name: 'Refuse erasure'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Erasure for Cara Lind refused.'})).toBeVisible();
    await expect(page.getByRole('heading', {name: 'Requests to approve (0)'})).toBeVisible();
  });

  test('explains erasure before it is asked', async ({page, world}) => {
    await world('empty', 'ana');
    await signIn(page, '/data-requests');
    await expect(page.locator('.answer')).toHaveText('You have not asked for your data yet.');
    await page.getByRole('button', {name: 'Ask to erase my personal data…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Ask to erase your personal data?'});
    await expect(dialog.locator('.consequences')).toContainText('This cannot be undone. Your membership ends when it runs.');
    await dialog.getByRole('button', {name: 'Ask to erase my data'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Asked to erase your personal data.'})).toBeVisible();
  });
});
