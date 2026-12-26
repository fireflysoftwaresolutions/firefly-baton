import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Data requests', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same requests.');

  test('downloads the copy once and says baton deleted it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/my-data');
    const context = page.locator('.page-head .context');
    await expect(context).toHaveText('Your copy is ready to download once; 1 erasure waits for an admin');
    await expect(page.getByRole('heading', {name: 'What baton holds about you'})).toBeVisible();
    await expectAccessible(page);
    const download = page.waitForEvent('download');
    await page.getByRole('button', {name: 'Download once'}).click();
    expect((await download).suggestedFilename()).toMatch(/^baton-data-acme-\d{4}-\d{2}-\d{2}\.json$/);
    await expect(page.getByRole('status').filter({hasText: 'Downloaded.'})).toHaveText('Downloaded. baton deleted its copy; ask for a new one any time.');
    // The fixture stamps the download with the machine's clock, so the time may carry its day.
    await expect(context).toHaveText(/^You downloaded your copy at ([A-Z][a-z]{2} \d{1,2}, )?\d\d:\d\d; baton deleted it; 1 erasure waits for an admin$/);
    await expect(page.locator('.data-list .row-item').first()).toContainText(/Downloaded ([A-Z][a-z]{2} \d{1,2}, )?\d\d:\d\d/);
    await expect(page.getByRole('button', {name: 'Download a copy of my data'})).toBeEnabled();
  });

  test('shows a failed export as failed and lets the member ask for a new copy', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/my-data');
    const context = page.locator('.page-head .context');
    await expect(context).toHaveText('baton could not prepare your copy; ask for a new one');
    const row = page.locator('.data-list .row-item').first();
    await expect(row.locator('bt-state-chip')).toHaveText('Failed');
    await expect(row).toContainText('Could not be prepared');
    await expect(row.getByRole('button', {name: 'Download once'})).toHaveCount(0);
    await expectAccessible(page);
    const ask = page.getByRole('button', {name: 'Download a copy of my data'});
    await expect(ask).toBeEnabled();
    await ask.click();
    await expect(page.getByRole('status').filter({hasText: 'Preparing your copy.'})).toHaveText('Preparing your copy. It is ready within 1 hour; you get an inbox notice.');
    await expect(context).toHaveText('Your copy is being prepared, ready within 1 hour');
    await expect(page.locator('.data-list .row-item').nth(1).locator('bt-state-chip')).toHaveText('Failed');
  });

  test('names the work while it asks for a copy, keeping focus and the button’s width', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/my-data');
    // The ask waits until the test has seen the button at work.
    let answer: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/v1/data-requests', async (route) => {
      if (route.request().method() === 'POST') await answered;
      await route.continue();
    });
    const ask = page.getByRole('button', {name: 'Download a copy of my data'});
    const before = (await ask.boundingBox())!.width;
    await ask.focus();
    await page.keyboard.press('Enter');
    const working = page.getByRole('button', {name: 'Asking for your copy…'});
    await expect(working).toHaveAttribute('aria-busy', 'true');
    await expect(working).toBeFocused();
    expect(Math.abs((await working.boundingBox())!.width - before)).toBeLessThan(0.5);
    answer();
    await expect(page.getByRole('status').filter({hasText: 'Preparing your copy.'})).toBeVisible();
  });

  test('keeps focus on the button after the ask, which sends nothing while baton prepares the copy', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/my-data');
    let asks = 0;
    page.on('request', (request) => {
      if (request.method() === 'POST' && new URL(request.url()).pathname === '/v1/data-requests') asks++;
    });
    const ask = page.getByRole('button', {name: 'Download a copy of my data'});
    await ask.focus();
    await page.keyboard.press('Enter');
    await expect(page.locator('.page-head .context')).toHaveText('Your copy is being prepared, ready within 1 hour');
    await expect(ask).toBeFocused();
    await expect(ask).toHaveAttribute('aria-disabled', 'true');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('status').filter({hasText: 'Preparing your copy.'})).toHaveCount(1);
    expect(asks).toBe(1);
  });

  test('approves an erasure only after a fresh sign-in, keeping the reason', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow is the same on a phone; it runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/org/data-requests');
    await page.getByRole('button', {name: 'Refuse…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Refuse the erasure of Cara Lind’s data?'});
    await dialog.getByLabel('Why, shown to Cara Lind').fill('A legal hold applies to the ledger records for now.');
    await dialog.getByRole('button', {name: 'Refuse the erasure'}).click();
    const panel = dialog.getByRole('region', {name: 'Sign in again to confirm it is you'});
    await expect(panel).toContainText('Your last sign-in was at 08:10; this needs one from the last 15 minutes.');
    const popup = page.waitForEvent('popup');
    await panel.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await expect(dialog.getByRole('status')).toContainText('Your reason is kept; check it and refuse when ready.');
    await expect(dialog.getByLabel('Why, shown to Cara Lind')).toHaveValue('A legal hold applies to the ledger records for now.');
    await dialog.getByRole('button', {name: 'Refuse the erasure'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Erasure refused for Cara Lind.'})).toBeVisible();
    await expect(page.getByText('No erasure waits for an admin')).toBeVisible();
  });

  test('shows each request’s name whole on a phone, on up to two lines beside its state', async ({page, world, isMobile}) => {
    test.skip(!isMobile, 'A phone has no hover to read a cut name.');
    await world('full', 'lea');
    await signIn(page, '/org/data-requests');
    const names = page.locator('.data-list .row-item > .cell:first-child .trunc');
    await expect(names.filter({hasText: 'asks to erase their data'})).toHaveCount(1);
    const cut = await names.evaluateAll((all) => all.filter((name) => name.scrollWidth > name.clientWidth + 1 || name.scrollHeight > name.clientHeight + 1).map((name) => name.textContent?.trim()));
    expect(cut).toEqual([]);
  });

  test('explains erasure before it is asked', async ({page, world}) => {
    await world('empty', 'ana');
    await signIn(page, '/my-data');
    await expect(page.locator('.page-head .context')).toHaveText('You have not asked for your data yet');
    await expect(page.getByRole('heading', {name: 'Your requests appear here'})).toBeVisible();
    await page.getByRole('button', {name: 'Ask to erase my personal data…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Ask to erase your personal data?'});
    await expect(dialog.locator('.consequences')).toContainText('The record of the work stays and still verifies. This cannot be undone.');
    await dialog.getByRole('button', {name: 'Ask to erase my data'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Erasure asked.'})).toHaveText('Erasure asked. An admin answers within 30 days.');
    await expect(page.locator('.page-head .context')).toHaveText(/^Your erasure waits for an admin, due by .+$/);
    await expect(page.getByRole('button', {name: 'Ask to erase my personal data…'})).toBeDisabled();
  });
});
