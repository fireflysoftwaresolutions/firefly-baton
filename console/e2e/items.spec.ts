import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Work items and a work item', () => {
  test.skip(realServer, 'The work item flows run on the fixture world until the server seeds the same moment.');

  test('lists what is open in Now with who has it and what is blocked', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/items');
    await expect(page.locator('.answer')).toHaveText('5 items in Now. 1 is blocked; 1 waits for review.');
    await expect(page.getByRole('navigation', {name: 'Buckets'}).getByRole('link', {name: /Now/})).toHaveAttribute('aria-current', 'page');
    const table = page.getByRole('table', {name: 'Work items in Now, Payments'});
    await expect(table.getByRole('row')).toHaveCount(isMobile ? 5 : 6);
    await expect(table).toContainText('blocked by T-ihu5e4queu11');
    if (isMobile) {
      await expect(table.locator('thead')).toBeHidden();
      await expect(page.getByLabel('Sort by')).toBeVisible();
      const state = table.locator('tbody tr').first().locator('td[data-label=State]');
      expect(await state.evaluate((cell) => getComputedStyle(cell, '::before').content)).toBe('"State"');
      await page.getByLabel('Sort by').selectOption('due:ascending');
      await expect(table.locator('tbody tr').first()).toContainText('Fee rounding for JPY');
    } else {
      await table.getByRole('button', {name: 'Due'}).click();
      await expect(table.getByRole('columnheader', {name: 'Due'})).toHaveAttribute('aria-sort', 'ascending');
      await expect(table.locator('tbody tr').first()).toContainText('Fee rounding for JPY');
    }
    await expectAccessible(page);
  });

  test('shows another bucket and the filters in the address', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/items');
    await page.getByRole('navigation', {name: 'Buckets'}).getByRole('link', {name: /Next/}).click();
    await expect(page).toHaveURL(/bucket=next/);
    await expect(page.locator('.answer')).toHaveText('4 items in Next. Nothing is blocked.');
    await page.goto('/p/acme/payments/items?label=fees');
    await expect(page.locator('.answer')).toHaveText('1 item in Now match these filters. 1 waits for review.');
    await page.getByRole('button', {name: 'Remove the filter Label: fees'}).click();
    await expect(page).not.toHaveURL(/label=/);
  });

  test('reads an item and posts a comment that mentions someone, chosen from the suggestions', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/items/T-ihu5cyodam75');
    await expect(page.getByRole('heading', {level: 1, name: 'Refunds API'})).toBeVisible();
    await expect(page).toHaveTitle('Refunds API · baton');
    // The assignee, lock, due date, blockers and children come before the context, beside it on wide screens.
    const details = (await page.getByRole('complementary', {name: 'Item details'}).boundingBox())!;
    const description = (await page.getByRole('region', {name: 'Description'}).boundingBox())!;
    if (page.viewportSize()!.width < 1100) expect(details.y).toBeLessThan(description.y);
    else expect(details.x).toBeGreaterThan(description.x);
    await expect(page.locator('.answer')).toHaveText('Locked by Ana Ruiz on feat/refunds. It renews while Ana works on it and lapses at 18:02 if no session works there.');
    await expect(page.locator('.criteria li').first()).toContainText('Refund amounts keep the original currency');
    const comments = page.getByRole('tabpanel', {name: /Comments/});
    await expect(comments.locator('.comment').first()).toContainText('rounding differs for JPY, Ana Ruiz can you check?');
    const field = comments.getByRole('textbox', {name: /^Comment/});
    await field.click();
    await field.pressSequentially('Checked with @be');
    await expect(comments.getByRole('listbox')).toContainText('Ben Okafor');
    await field.press('Enter');
    await expect(field).toHaveValue('Checked with @ben-okafor ');
    await field.pressSequentially('the rounding is fixed.');
    await comments.getByRole('button', {name: 'Comment', exact: true}).click();
    await expect(field).toHaveValue('');
    const posted = comments.locator('.comment').last();
    await expect(posted).toContainText('Checked with Ben Okafor the rounding is fixed.');
    await expect(posted.locator('.mention')).toHaveText('Ben Okafor');
    await expect(posted.getByRole('button', {name: 'Edit your comment'})).toBeVisible();
    // Checked from the top of the page: scrolled to the new comment, the sticky header covers the tabs, which axe's
    // target-size rule counts as a covered target (focus scrolling keeps focused controls clear with scroll-padding).
    await page.evaluate(() => window.scrollTo(0, 0));
    await expectAccessible(page);
  });

  test('keeps the comment text when baton does not answer', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/items/T-ihu5cyodam75');
    await page.route('**/v1/items/T-ihu5cyodam75/comments', (route) => (route.request().method() === 'POST' ? route.abort() : route.fallback()));
    const comments = page.getByRole('tabpanel', {name: /Comments/});
    const field = comments.getByRole('textbox', {name: /^Comment/});
    await field.fill('This must not be lost');
    await comments.getByRole('button', {name: 'Comment', exact: true}).click();
    await expect(comments.getByRole('alert')).toHaveText('Your comment was not posted: baton did not answer. Try again in a moment. Your text is kept below.');
    await expect(field).toHaveValue('This must not be lost');
  });

  test('watches an item and reads its changelog', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/items/T-ihu5cyodam75');
    await page.getByRole('button', {name: 'Watch'}).click();
    await expect(page.getByRole('button', {name: 'Stop watching'})).toHaveAttribute('aria-pressed', 'true');
    await page.getByRole('tab', {name: /Changelog/}).click();
    await expect(page.getByRole('tabpanel', {name: /Changelog/})).toContainText('Moved from Ready to In progress');
  });
});
