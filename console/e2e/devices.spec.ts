import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Devices and connectors', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same devices.');

  test('revokes a device of one’s own, computing what it does', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/devices');
    await expect(page.locator('.answer')).toHaveText('You have 2 devices and 1 connector. lea-mbp is active now.');
    await expectAccessible(page);
    await page.getByRole('button', {name: 'Manage lea-studio'}).click();
    const sheet = page.getByRole('dialog', {name: 'lea-studio'});
    await sheet.getByRole('button', {name: 'Revoke this device…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Revoke lea-studio?'});
    await expect(dialog.locator('.consequences')).toContainText('No session runs on it now, so no claim is released.');
    await dialog.getByLabel('I no longer use it.').check();
    await dialog.getByLabel('Reason').fill('Sold the studio machine');
    await dialog.getByRole('button', {name: 'Revoke lea-studio'}).click();
    await expect(page.getByRole('status').filter({hasText: 'lea-studio revoked.'})).toHaveText('lea-studio revoked. Its tokens stop working within 5 seconds.');
    await expect(page.locator('.answer')).toHaveText('You have 1 device and 1 connector. lea-mbp is active now.');
  });

  test('makes a connector token, shows it once, and clears it', async ({page, world}) => {
    await world('empty', 'ana');
    await signIn(page, '/devices');
    await expect(page.getByRole('heading', {name: 'Connect Claude'})).toBeVisible();
    await page.getByRole('button', {name: 'Use a token instead'}).click();
    const form = page.getByRole('form', {name: 'Make a connector token'});
    await expect(form.getByLabel('See the board, work items and plans')).toBeChecked();
    await expect(form.getByLabel('Start and change work items')).not.toBeChecked();
    await form.getByRole('button', {name: 'Make token'}).click();
    const secret = page.getByRole('region', {name: 'Copy it now. baton shows it once.'});
    await expect(secret).toContainText('btn_con_');
    await expect(secret).toContainText('Add a request header: name Authorization');
    await secret.getByRole('button', {name: 'I copied it'}).click();
    await expect(page.getByText('btn_con_')).toHaveCount(0);
  });

  test('an admin revokes another member’s device after a fresh sign-in, naming the owner and the claims', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/devices?view=everyone');
    await expect(page.locator('.answer')).toHaveText('Acme has 7 devices and 2 connectors. 12 sessions run on them now.');
    await page.getByRole('button', {name: 'Revoke… ana-mbp'}).click();
    const dialog = page.getByRole('dialog', {name: 'Revoke Ana Ruiz’s ana-mbp?'});
    await expect(dialog.locator('.consequences')).toContainText('Its 3 live sessions end. src/api/** and docs/refunds.md stay in Ana’s handoff to you.');
    await expect(dialog.locator('.consequences')).toContainText('Ana is told in the inbox, with your reason.');
    await dialog.getByLabel(/^Reason \(shown to Ana Ruiz/).fill('Reported stolen with her bag on Dec 20');
    await dialog.getByRole('button', {name: 'Revoke ana-mbp'}).click();
    const popup = page.waitForEvent('popup');
    await dialog.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await expect(dialog.getByRole('status')).toContainText('Your reason is kept; check it and revoke when ready.');
    await dialog.getByRole('button', {name: 'Revoke ana-mbp'}).click();
    await expect(page.getByRole('status').filter({hasText: 'ana-mbp revoked.'})).toHaveText('ana-mbp revoked. Its tokens stop working within 5 seconds; Ana is told in the inbox.');
  });
});
