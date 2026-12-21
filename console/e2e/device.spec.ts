import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Approve a device', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same sign-ins.');

  test('shows what to compare, offers Deny first, and approves with the name given', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/device?code=wdjb-mjht');
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Sign in a device?');
    await expect(page.locator('.code')).toHaveText('WDJB-MJHT');
    await expect(page.locator('.code')).toHaveAttribute('aria-hidden', 'true');
    await expect(page.getByText('Code W D J B, M J H T')).toBeAttached();
    const buttons = page.locator('main .device .actions button');
    await expect(buttons).toHaveText(['Deny', 'Approve lea-studio']);
    await expect(page.locator('.facts')).toContainText('Spain');
    await expectAccessible(page);
    await page.getByLabel('Device name').fill('lea-studio-2');
    await page.getByRole('button', {name: 'Approve lea-studio-2'}).click();
    await expect(page.getByRole('heading', {level: 1})).toHaveText('lea-studio-2 is signed in.');
    expect(consoleErrors).toEqual([]);
  });

  test('denies a sign-in the reader did not start', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/device?code=WDJB-MJHT');
    await page.getByRole('button', {name: 'Deny'}).click();
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Sign-in denied.');
    await expect(page.getByText('If you did not run baton login, tell your admin.')).toBeVisible();
  });

  test('asks for the code when the link has none, and keeps a wrong one in the field', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/device');
    await page.getByLabel('Enter the code your terminal shows').fill('wdjbmjhx');
    await page.getByRole('button', {name: 'Continue'}).click();
    await expect(page.getByRole('alert')).toHaveText('No sign-in waits for WDJB-MJHX. Check the code in your terminal.');
    await expect(page.getByLabel('Enter the code your terminal shows')).toHaveValue('WDJB-MJHX');
  });

  test('gives admin rights only after a fresh sign-in', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/device?code=KRTN-PWQL');
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Give this terminal admin rights?');
    await page.getByRole('button', {name: 'Approve admin rights'}).click();
    const panel = page.getByRole('region', {name: 'Sign in again to confirm it is you'});
    await expect(panel).toContainText('Your last sign-in was at 08:10; this needs one from the last 15 minutes.');
    await expect(panel.locator('button')).toHaveText(['Deny', 'Sign in with Acme ID']);
    const popup = page.waitForEvent('popup');
    await panel.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await expect(page.getByRole('status').filter({hasText: 'Signed in again'})).toBeVisible();
    await page.getByRole('button', {name: 'Approve admin rights'}).click();
    await expect(page.getByRole('heading', {level: 1})).toHaveText(/^lea-mbp has admin rights until .+\.$/);
  });

  test('tells a member who is not an admin that only admins approve admin rights', async ({page, world}) => {
    await world('full', 'ana');
    await signIn(page, '/device?code=KRTN-PWQL');
    await expect(page.getByText('Only Acme admins can approve this.')).toBeVisible();
    await expect(page.getByRole('button', {name: 'Approve admin rights'})).toHaveCount(0);
    await expect(page.getByRole('button', {name: 'Deny'})).toBeVisible();
  });

  test('says when a code expired, is locked, or was used', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/device?code=XPRD-OLDC');
    await expect(page.getByText(/This code expired at .+\. Run baton login again for a new one\./)).toBeVisible();
    await page.goto('/device?code=LOCK-EDTR');
    await expect(page.getByText('This code is locked after 5 tries. Run baton login again for a new one.')).toBeVisible();
    await page.goto('/device?code=USED-CODE');
    await expect(page.getByText('This code was already used. If that was not you, revoke the device in Devices.')).toBeVisible();
    await expect(page.getByRole('link', {name: 'Open devices'})).toBeVisible();
  });
});
