import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Members', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same members.');

  test('removes a member, naming where the work goes', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/members');
    await expect(page.locator('.answer')).toHaveText('Acme has 8 members in 2 teams. 1 placeholder from the devkit import waits to be merged.');
    await expectAccessible(page);
    await page.getByRole('button', {name: 'Remove from Acme… Ana Ruiz'}).click();
    const dialog = page.getByRole('dialog', {name: 'Remove Ana Ruiz from Acme?'});
    await expect(dialog.getByLabel('Successor')).toHaveValue('mbr_lea');
    await expect(dialog.locator('.consequences')).toContainText('4 live sessions end now, and Ana’s 2 devices and 3 tokens stop working within 5 seconds.');
    await expect(dialog.locator('.consequences')).toContainText(
      'Ana’s claims on src/api/** and docs/refunds.md move to Lea Park’s Claude Code session on lea-mbp with new tokens, and so does the lock on Refunds API. Ana’s pending handoff to Lea Park is accepted with them.',
    );
    await dialog.getByLabel('Reason (kept in the organization journal)').fill('Left Acme on Dec 21');
    await dialog.getByRole('button', {name: 'Remove Ana Ruiz'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Ana Ruiz removed.'})).toHaveText('Ana Ruiz removed. Lea Park holds Ana’s 4 claims.');
  });

  test('merges the import placeholder after a fresh sign-in', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/members');
    await page.getByRole('button', {name: 'Merge into a member… ana@old-mac'}).click();
    const dialog = page.getByRole('dialog', {name: 'Merge ana@old-mac into a member?'});
    await dialog.getByLabel('Member').selectOption({label: 'Ana Ruiz'});
    await expect(dialog.locator('.consequences')).toContainText('1,204 imported records, 312 items, 4 plans, 2,400 lessons and 88 comments are attributed to Ana Ruiz from now on.');
    await expect(dialog.locator('.consequences')).toContainText('This cannot be undone.');
    await dialog.getByLabel('Reason (kept in the organization journal)').fill('ana@old-mac is Ana’s old laptop');
    await dialog.getByRole('button', {name: 'Merge into Ana Ruiz'}).click();
    const popup = page.waitForEvent('popup');
    await dialog.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await dialog.getByRole('button', {name: 'Merge into Ana Ruiz'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Merged.'})).toHaveText('Merged. Ana Ruiz is now named on 1,204 imported records, 312 items and 2,400 lessons.');
    await expect(page.locator('.answer')).toHaveText('Acme has 8 members in 2 teams.');
  });

  test('shows a member their own team, read-only', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/members');
    await expect(page.locator('.answer')).toHaveText('The Payments team has 4 members.');
    await expect(page.getByRole('button', {name: /Remove from/})).toHaveCount(0);
  });
});
