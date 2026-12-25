import {expect, expectAccessible, expectLandedOn, realServer, signIn, test} from './support.ts';

test.describe('A work item', () => {
  test.skip(realServer, 'The work item flows run on the fixture world until the server seeds the same moment.');

  test('lands on the comment a link names on a fresh load, below the top bar, once the comments have loaded', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/inbox');
    // A fresh load of a link to Lea's comment on Refunds API: the item and its comments load after the navigation.
    await page.goto('/items/T-ihu5cyodam75#cmt_approved');
    await expectLandedOn(page.locator('li#cmt_approved'));
    expect(consoleErrors).toEqual([]);
  });

  test('opens a section of the report: who does what, its work and results, and what it waits on', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/items/DOC-ii8w0c3fbyxa');
    await expect(page.getByRole('heading', {level: 1, name: '3 Fees by country'})).toBeVisible();
    await expect(page.locator('.answer')).toHaveText('You hold the lock; it lapses at 18:12 unless you keep working');
    const who = page.getByRole('region', {name: 'Who does what'});
    await expect(who.locator('.raci-row .name')).toHaveText(['Lea Park · Claude Cowork', 'Lea Park', 'Ben Okafor', 'Raj Mehta']);
    await expect(who.locator('.meta')).toHaveText('From EU fee launch plan');
    const details = page.getByRole('region', {name: 'Details'});
    await expect(details.locator('dd').filter({hasText: 'EU fee volumes'})).toHaveText('EU fee volumes, in progress');
    await expect(details.locator('dd').filter({hasText: 'Pricing proposal'})).toHaveText('Pricing proposal');
    const work = page.getByRole('region', {name: 'Work and results'});
    await expect(work.locator('.row-item').first()).toContainText('Drafting the NL row');
    // A result reads by its name, then its kind (as the Run view names it); its key stays in the Trace link's name.
    await expect(work.locator('.row-item.result .cell').first()).toHaveText('EU fee report.docx v4 · Document version');
    await expect(page.locator('.criteria li')).toHaveText(['Done: Every fee cites a source from 2025 or later', 'Not done: The volume table uses sales.orders v13']);
    await expect(page.getByRole('region', {name: 'Comments'}).locator('.comment')).toHaveCount(2);
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('keeps an activity title too long for its cell inside a phone screen', async ({page, world, consoleErrors}) => {
    // Only a phone's Work and results cell is narrower than a long activity title: both projects run it at 390 px.
    await page.setViewportSize({width: 390, height: 844});
    await world('full', 'lea');
    // An agent names its activity in its own words, longer than the cell at 390 px.
    await page.route('**/v1/activities*', async (route) => {
      const response = await route.fetch();
      const answer = (await response.json()) as {items: {id: string; title: string}[]};
      const nl = answer.items.find((activity) => activity.id === 'act_fees_nl')!;
      nl.title = 'Drafting the NL row of the fees table with every footnote and source the reviewers asked for';
      await route.fulfill({response, json: answer});
    });
    await signIn(page, '/items/DOC-ii8w0c3fbyxa');
    const work = page.getByRole('region', {name: 'Work and results'});
    await expect(work.locator('.row-item').first()).toContainText('Drafting the NL row of the fees table');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()?.width);
    expect(consoleErrors).toEqual([]);
  });

  test('reads an item and posts a comment that mentions someone, chosen from the suggestions', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/items/T-ihu5cyodam75');
    await expect(page.getByRole('heading', {level: 1, name: 'Refunds API'})).toBeVisible();
    await expect(page).toHaveTitle('Refunds API · Payments · baton');
    // Who does what and the details sit beside the work from 1100 px, follow it between 760 and 1100 px, and come
    // before it on a phone (D782).
    const details = (await page.getByRole('complementary', {name: 'Item details'}).boundingBox())!;
    const description = (await page.getByRole('region', {name: 'What it is'}).boundingBox())!;
    const width = page.viewportSize()!.width;
    if (width < 760) expect(details.y).toBeLessThan(description.y);
    else if (width < 1100) expect(details.y).toBeGreaterThan(description.y);
    else expect(details.x).toBeGreaterThan(description.x);
    await expect(page.locator('.answer')).toHaveText('Locked by Ana Ruiz on feat/refunds; it lapses at 18:02 unless Ana keeps working');
    // Ana and Ben worked on it, Lea did not: the item read counts none of it for her.
    await expect(page.getByRole('complementary', {name: 'Item details'}).locator('dt:has(button:text-is("Spent")) + dd')).toHaveText(/^Not shown yet/);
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

  test('puts what an item waits on and its parts above what it is and its comments on a phone (D782)', async ({page, world, isMobile}) => {
    test.skip(!isMobile, 'Only a phone stacks the columns.');
    await world('full', 'lea');
    await signIn(page, '/items/T-ihu5cyodam75');
    const top = async (locator: ReturnType<typeof page.locator>) => (await locator.boundingBox())!.y;
    const details = page.getByRole('heading', {level: 2, name: 'Details'});
    await expect(page.getByRole('term').filter({hasText: 'Waits on'})).toBeVisible();
    expect(await top(details)).toBeLessThan(await top(page.getByRole('heading', {level: 2, name: 'What it is'})));
    expect(await top(details)).toBeLessThan(await top(page.getByRole('heading', {level: 2, name: 'Comments'})));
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
    // Its changes are the item's Changes tab (D421), also reached from the More menu.
    await page.getByRole('button', {name: 'More for this item'}).click();
    await page.getByRole('link', {name: 'See its changes'}).click();
    await expect(page).toHaveURL(/\/items\/T-ihu5cyodam75\/changes$/);
    await expect(page.getByRole('navigation', {name: 'Views of the item'}).getByRole('link', {name: 'Changes'})).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('region', {name: 'Changes to Refunds API'})).toContainText('Moved from Ready to In progress');
    await page.getByRole('navigation', {name: 'Views of the item'}).getByRole('link', {name: 'Details'}).click();
    await expect(page.getByRole('region', {name: 'What it is'})).toBeVisible();
  });
});
