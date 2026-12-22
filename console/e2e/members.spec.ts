import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Members', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same members.');

  test('removes a member, naming where the work goes', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/members');
    await expect(page.locator('.page-head .context')).toHaveText('8 people in Acme; 1 placeholder from the devkit import waits to be merged');
    await expect(page.getByRole('status').filter({hasText: 'came from the devkit import'})).toContainText('It names 1,204 imported records that could not be matched to a member.');
    const raj = page.locator('.org-members .row-item').filter({hasText: 'Raj Mehta'});
    await expect(raj).toContainText('Away until Jan 6');
    await expect(raj).toContainText('Ledger');
    await expectAccessible(page);
    await page.getByRole('button', {name: 'More for Ana Ruiz'}).click();
    await page.getByRole('button', {name: 'Remove from Acme…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Remove Ana Ruiz from Acme?'});
    await expect(dialog.getByLabel('Who takes Ana’s work')).toHaveValue('mbr_lea');
    await expect(dialog.locator('.consequences')).toContainText('4 live sessions end now, and Ana’s 2 devices and 3 tokens stop working within 5 seconds.');
    await expect(dialog.locator('.consequences')).toContainText(
      'Ana’s claims on src/api/** and docs/refunds.md move to Lea Park’s Claude Code session on lea-mbp with new tokens, and so does the lock on Refunds API. Ana’s pending handoff to Lea Park is accepted with them.',
    );
    await dialog.getByLabel('Why, kept in the organization’s journal').fill('Left Acme on Dec 21');
    await dialog.getByRole('button', {name: 'Remove Ana Ruiz'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Ana Ruiz removed.'})).toHaveText('Ana Ruiz removed. Lea Park holds Ana’s 4 claims.');
    expect(consoleErrors).toEqual([]);
  });

  test('merges the import placeholder after a fresh sign-in', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/members');
    await page.getByRole('button', {name: 'Merge… ana@old-mac'}).first().click();
    const dialog = page.getByRole('dialog', {name: 'Merge ana@old-mac into a member?'});
    await dialog.getByLabel('Member').selectOption({label: 'Ana Ruiz'});
    await expect(dialog.locator('.consequences')).toContainText('1,204 imported records, 312 items, 4 plans, 2,400 lessons and 88 comments are attributed to Ana Ruiz from now on.');
    await expect(dialog.locator('.consequences')).toContainText('This cannot be undone.');
    await dialog.getByLabel('Why, kept in the organization’s journal').fill('ana@old-mac is Ana’s old laptop');
    await dialog.getByRole('button', {name: 'Merge into Ana Ruiz'}).click();
    const popup = page.waitForEvent('popup');
    await dialog.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await dialog.getByRole('button', {name: 'Merge into Ana Ruiz'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Merged.'})).toHaveText('Merged. Ana Ruiz is now named on 1,204 imported records, 312 items and 2,400 lessons.');
    await expect(page.locator('.page-head .context')).toHaveText('8 people in Acme');
    await expect(page.locator('.org-members')).not.toContainText('ana@old-mac');
    await expect(page.getByRole('status').filter({hasText: 'came from the devkit import'})).toHaveCount(0);
  });

  test('lists the organization’s people read-only for someone who is not an admin', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/members');
    await expect(page.locator('.page-head .context')).toHaveText('8 people in Acme');
    await expect(page.locator('.org-members .row-item').filter({hasText: 'Ben Okafor'})).toContainText('(you)');
    await expect(page.getByRole('button', {name: /^More for/})).toHaveCount(0);
    await expect(page.getByRole('button', {name: 'Invite people'})).toHaveCount(0);
    await expect(page.getByText('ana@old-mac')).toHaveCount(0);
  });
});
