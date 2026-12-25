import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Project policy', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same policy.');

  test('reviews a change with its reach and saves it with a reason', async ({page, world, isMobile, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/settings/claim-rules');
    const context = page.locator('.page-head .context');
    await expect(context).toHaveText('Version 6 by Lea Park, Dec 18: “Shorter wait for the launch week”');
    await expect(page.getByText('These apply only to acme/fee-engine, the project’s one repository.')).toBeVisible();
    await expectAccessible(page);
    await page.getByLabel('Stop it until the holder lets go').check();
    await expect(page.getByText('Not saved: you changed this from Warn to Stop')).toBeVisible();
    const bar = page.getByRole('region', {name: 'Unsaved changes'});
    await expect(bar).toContainText('1 change not saved: when two agents want the same part, Warn to Stop.');
    await bar.getByRole('button', {name: 'Review the change'}).click();
    const dialog = page.getByRole('dialog', {name: 'Save the policy of EU fee launch?'});
    await expect(dialog).toContainText(/It affects \d+ (person|people) and \d+ live agent sessions?\./);
    await expect(dialog.locator('.consequences')).toContainText('Coding agents in EU fee launch are stopped, not warned, when they edit a path someone holds.');
    await expect(dialog.locator('.consequences')).toContainText('Claims on documents, data and questions stay advisory: an edit in Word or Excel is never stopped.');
    await expect(dialog.locator('.consequences')).toContainText('It applies to new claims at once and to existing ones at their next renewal; nothing is cut short.');
    await dialog.getByLabel('Why, kept with version 7').fill('Hard stops while the fee engine changes.');
    await dialog.getByRole('button', {name: 'Save the policy'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Saved as version 7.'})).toBeVisible();
    // The fixture stamps the save with the machine's clock, so the day reads "today" or that day's date.
    await expect(context).toHaveText(/^Version 7 by Lea Park, (today|[A-Z][a-z]{2} \d{1,2}): “Hard stops while the fee engine changes\.”$/);
    await expect(page.getByRole('region', {name: 'Unsaved changes'})).toHaveCount(0);
    // The bar that opened the review is gone: focus is on the saved choice, never on the page.
    await expect(page.getByLabel('Stop it until the holder lets go')).toBeFocused();
    if (!isMobile) await expect(page.getByText('Set for EU fee launch').first()).toBeVisible();
    expect(consoleErrors).toEqual([]);
  });

  test('keeps focus on the choice Lea changed when she discards it by keyboard, never on the page', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/settings/claim-rules');
    const warn = page.getByLabel('Warn, and let the work go ahead');
    await warn.focus();
    await page.keyboard.press('ArrowDown');
    await expect(page.getByLabel('Stop it until the holder lets go')).toBeChecked();
    const bar = page.getByRole('region', {name: 'Unsaved changes'});
    await bar.getByRole('button', {name: 'Discard'}).focus();
    await page.keyboard.press('Enter');
    await expect(bar).toHaveCount(0);
    await expect(warn).toBeChecked();
    await expect(warn).toBeFocused();
  });

  test('asks for a fresh sign-in before it saves, keeping the reason', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/settings/claim-rules');
    await page.getByLabel('Stop it until the holder lets go').check();
    await page.getByRole('region', {name: 'Unsaved changes'}).getByRole('button', {name: 'Review the change'}).click();
    const dialog = page.getByRole('dialog', {name: 'Save the policy of EU fee launch?'});
    await dialog.getByLabel('Why, kept with version 7').fill('Hard stops while the fee engine changes.');
    await dialog.getByRole('button', {name: 'Save the policy'}).click();
    const popup = page.waitForEvent('popup');
    await dialog.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await expect(dialog.getByRole('status')).toContainText('Your reason is kept; check it and save when ready.');
    await expect(dialog.getByLabel('Why, kept with version 7')).toHaveValue('Hard stops while the fee engine changes.');
    await dialog.getByRole('button', {name: 'Save the policy'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Saved as version 7.'})).toBeVisible();
  });

  test('says when a number is out of range and refuses to review it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/settings/claim-rules');
    const lease = page.getByLabel('A claim after its session’s last sign of life');
    await lease.fill('90');
    await lease.blur();
    await expect(page.getByText('Use 2 to 60 minutes.')).toBeVisible();
    await expect(lease).toHaveAttribute('aria-invalid', 'true');
    await expect(page.getByRole('region', {name: 'Unsaved changes'}).getByRole('button', {name: 'Review the change'})).toBeDisabled();
  });

  test('checks every pattern typed in a field before it takes them', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/settings/claim-rules');
    const exempt = page.getByLabel('Never claimed automatically');
    await expect(exempt).toHaveValue('uv.lock, package-lock.json, **/dist/**');
    await exempt.fill('uv.lock, src/[ab].py');
    await exempt.blur();
    await expect(page.getByRole('alert').filter({hasText: 'src/[ab].py'})).toHaveText('src/[ab].py: Use literal names, * inside a name or ** across folders. ? [ ] { } and \\ are not allowed.');
    await expect(page.getByRole('region', {name: 'Unsaved changes'})).toHaveCount(0);
    await exempt.fill('uv.lock, **/dist/**');
    await exempt.blur();
    await expect(page.getByRole('region', {name: 'Unsaved changes'})).toContainText('1 change not saved: never claimed automatically, uv.lock, package-lock.json, **/dist/** to uv.lock, **/dist/**.');
  });

  test('shows what someone else saved meanwhile and keeps the reader’s edits on it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/settings/claim-rules');
    await page.getByLabel('A claim after its session’s last sign of life').fill('15');
    await page.getByRole('button', {name: 'Review the change'}).click();
    // Someone else saves version 7 first.
    const other = await page.request.put('/v1/projects/prj_eu_fee_launch/policy', {
      headers: {'If-Match': '"6"', 'X-Baton-CSRF': 'csrf-fixture', 'Idempotency-Key': 'other-1'},
      data: {document: {wait_minutes: 20}, base_version: 6, reason: 'Shorter wait in line for the launch day.'},
    });
    expect(other.ok()).toBe(true);
    const dialog = page.getByRole('dialog', {name: 'Save the policy of EU fee launch?'});
    await dialog.getByLabel('Why, kept with version 7').fill('Longer leases while documents sync.');
    await dialog.getByRole('button', {name: 'Save the policy'}).click();
    const banner = page.getByRole('alert').filter({hasText: 'saved version 7 while you were editing'});
    await expect(banner).toContainText('Lea Park saved version 7 while you were editing');
    await expect(banner).toContainText('Lea changed waiting in line from 30 minutes to 20 minutes.');
    await banner.getByRole('button', {name: 'Load version 7, keep my edits'}).click();
    await expect(page.getByLabel('A claim after its session’s last sign of life')).toHaveValue('15');
    await expect(page.getByLabel('Waiting in line')).toHaveValue('20');
  });

  test('is read-only, with who to ask, for someone who cannot change it', async ({page, world}) => {
    await world('full', 'ana');
    await signIn(page, '/projects/acme/eu-fee-launch/settings/claim-rules');
    const banner = page.getByRole('status').filter({hasText: 'Maintainers and admins change the policy'});
    await expect(banner).toContainText('Ask Lea Park, its maintainer.');
    await expect(page.getByLabel('A claim after its session’s last sign of life')).toBeDisabled();
    await expect(page.getByRole('button', {name: /Review/})).toHaveCount(0);
  });
});
