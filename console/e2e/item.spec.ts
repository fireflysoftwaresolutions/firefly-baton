import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('A work item', () => {
  test.skip(realServer, 'The work item flows run on the fixture world until the server seeds the same moment.');

  test('opens a section of the report: who does what, its work and results, and what it waits on', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/items/DOC-ii8w0c3fbyxa');
    await expect(page.getByRole('heading', {level: 1, name: '3 Fees by country'})).toBeVisible();
    await expect(page.locator('.answer')).toHaveText('You hold the lock. It renews while you work on it and lapses at 18:12 if no session works there.');
    const who = page.getByRole('region', {name: 'Who does what'});
    await expect(who.locator('.raci-row .name')).toHaveText(['Lea Park · Claude Cowork', 'Lea Park', 'Ben Okafor', 'Raj Mehta']);
    await expect(who.locator('.meta')).toHaveText('From EU fee launch plan');
    const details = page.getByRole('region', {name: 'Details'});
    await expect(details.locator('dd').filter({hasText: 'EU fee volumes'})).toHaveText('EU fee volumes, in progress');
    await expect(details.locator('dd').filter({hasText: 'Pricing proposal'})).toHaveText('Pricing proposal');
    const work = page.getByRole('region', {name: 'Work and results'});
    await expect(work.locator('.row-item').first()).toContainText('Drafting the NL row');
    await expect(work).toContainText('Document version EU fee report.docx v4');
    await expect(page.locator('.criteria li')).toHaveText(['Done: Every fee cites a source from 2025 or later', 'Not done: The volume table uses sales.orders v13']);
    await expect(page.getByRole('region', {name: 'Comments'}).locator('.comment')).toHaveCount(2);
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('reads an item and posts a comment that mentions someone, chosen from the suggestions', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/items/T-ihu5cyodam75');
    await expect(page.getByRole('heading', {level: 1, name: 'Refunds API'})).toBeVisible();
    await expect(page).toHaveTitle('Refunds API · baton');
    // Who does what and the details sit beside the work from 1100 px, and follow it on narrower screens.
    const details = (await page.getByRole('complementary', {name: 'Item details'}).boundingBox())!;
    const description = (await page.getByRole('region', {name: 'What it is'}).boundingBox())!;
    if (page.viewportSize()!.width < 1100) expect(details.y).toBeGreaterThan(description.y);
    else expect(details.x).toBeGreaterThan(description.x);
    await expect(page.locator('.answer')).toHaveText('Locked by Ana Ruiz on feat/refunds. It renews while Ana works on it and lapses at 18:02 if no session works there.');
    await expect(page.locator('.criteria li').first()).toContainText('Refund amounts keep the original currency');
    const comments = page.getByRole('region', {name: 'Comments'});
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
    const comments = page.getByRole('region', {name: 'Comments'});
    const field = comments.getByRole('textbox', {name: /^Comment/});
    await field.fill('This must not be lost');
    await comments.getByRole('button', {name: 'Comment', exact: true}).click();
    await expect(comments.getByRole('alert')).toHaveText('Your comment was not posted: baton did not answer. Try again in a moment. Your text is kept below.');
    await expect(field).toHaveValue('This must not be lost');
  });

  test('watches an item and reads its changes', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/items/T-ihu5cyodam75');
    await page.getByRole('button', {name: 'Watch'}).click();
    await expect(page.getByRole('button', {name: 'Stop watching'})).toHaveAttribute('aria-pressed', 'true');
    await page.getByRole('button', {name: 'More for this item'}).click();
    await page.getByRole('button', {name: 'See its changes'}).click();
    const changes = page.getByRole('dialog', {name: 'Changes to Refunds API'});
    await expect(changes).toContainText('Moved from Ready to In progress');
    await page.keyboard.press('Escape');
    await expect(changes).toBeHidden();
  });
});
