import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Trace explorer', () => {
  test.skip(realServer, 'The trace flows run on the fixture world until the server seeds the same moment.');

  test('names a commit’s chain in one sentence and shows the evidence as an outline', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/trace');
    await expect(page.locator('.answer')).toHaveText('Trace a change to the work and the people behind it.');
    await page.getByLabel('Start from').fill('c3d4e5f');
    await page.getByRole('button', {name: 'Trace', exact: true}).click();
    await expect(page).toHaveURL(/from=commit(%3A|:)c3d4e5f/);
    await expect(page.locator('.answer')).toHaveText(
      'Commit c3d4e5f on feat/refunds came from item T-ihu5cyodam75 “Refunds API”, made by Ana Ruiz with Claude Code on ana-mbp, and was approved by Lea Park.',
    );
    const above = page.getByRole('link', {name: 'shown above'});
    await expect(above).toHaveCount(1);
    await above.click();
    await expect(page.locator('#node-session-ses_ana_cc')).toBeFocused();
    await expect(page.locator('.beyond span').first()).toHaveText('1 more record lies more than 3 links away.');
    await page.getByRole('button', {name: 'Follow 5 links'}).click();
    await expect(page).toHaveURL(/hops=5/);
    await expect(page.getByText('Refunds redesign, version 4', {exact: true})).toBeVisible();
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('opens a record’s details and traces from it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/trace?from=commit:c3d4e5f');
    await page.getByRole('button', {name: /^Details\s*:\s*Refunds API$/}).click();
    const sheet = page.getByRole('dialog', {name: 'Work item Refunds API'});
    await expect(sheet).toBeVisible();
    await expect(sheet.getByRole('button', {name: 'Copy the command item:T-ihu5cyodam75'})).toBeVisible();
    await sheet.getByRole('link', {name: 'Trace from here'}).click();
    await expect(page).toHaveURL(/from=item(%3A|:)T-ihu5cyodam75/);
    await expect(page.locator('.answer')).toHaveText(/^Work item Refunds API/);
  });

  test('asks an admin for a reason before opening another member’s older session', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/trace?from=commit:a1b2c3d');
    const form = page.locator('.restricted-body form');
    await expect(form.getByLabel('Why do you open Ana Ruiz’s older session?')).toBeVisible();
    await form.getByRole('button', {name: 'Open the session'}).click();
    await expect(form.getByRole('alert')).toHaveText('Write at least 10 characters, so the journal says why.');
    await form.getByLabel('Why do you open Ana Ruiz’s older session?').fill('Audit of the refunds release, Dec 18');
    await form.getByRole('button', {name: 'Open the session'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Opened.'})).toHaveText('Opened. Your read of Ana Ruiz’s session is in Acme’s journal, with your reason.');
    await expect(page.locator('.restricted-body')).toContainText('Opened: Claude Code on ana-mbp.');
  });

  test('tells a member that older sessions of others are for admins and auditors', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/trace?from=commit:a1b2c3d');
    await expect(page.locator('.restricted-body')).toHaveText('Ana Ruiz’s sessions older than 24 hours are visible to admins and auditors only.');
  });

  test('says when a start has no record or belongs to a project the reader cannot see', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/trace?from=commit:c3d4e5x');
    await expect(page.locator('.answer')).toHaveText('No record matches c3d4e5x. baton knows commits that its git hooks saw; check the SHA or start from the item.');
    await page.goto('/trace?from=commit:0ff1ce5');
    await expect(page.locator('.answer')).toHaveText('You can trace only projects you can see. 0ff1ce5 belongs to a project you cannot see.');
  });
});
