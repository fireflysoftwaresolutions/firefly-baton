import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

const PAGE = '/p/acme/payments/lessons';

test.describe('Lessons to confirm', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same lessons.');

  test('answers who each lesson reaches today and confirms one with its consequence', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, PAGE);
    await expect(page.locator('.answer')).toHaveText(
      '2,403 lessons in Payments wait for confirmation. The 3 that agents wrote reach only their authors’ agents; the 2,400 imported for ana@old-mac, a placeholder, reach no one yet.',
    );
    await expect(page.getByText('Lessons recorded in the console or the CLI, and imported lessons the importing member wrote, reach everyone without this step.')).toBeVisible();
    const filters = page.getByRole('group', {name: 'Written by'});
    await expect(filters.getByRole('button')).toHaveText(['All 2,403', 'Agents 3', 'Imported 2,400']);

    const ben = page.getByRole('article', {name: 'Ben Okafor’s agent wrote · Dec 20'});
    await expect(ben).toContainText('Run the refund tests with the ledger fixture loaded');
    await expect(ben).toContainText('Written by an agent');
    await expect(ben.locator('.lmeta')).toContainText('When an agent touches src/api/** or runs pytest');
    await expect(ben.locator('.lmeta code')).toHaveText(['src/api/**', 'pytest']);
    const confirm = ben.getByRole('button', {name: 'Confirm lesson'});
    await expect(confirm).toHaveAccessibleDescription(
      'Once confirmed, the agents of everyone in Payments get this lesson when they touch src/api/** or run pytest. Until then only Ben Okafor’s agents get it.',
    );
    const imported = page.getByRole('article', {name: 'ana@old-mac wrote, imported today'}).first();
    await expect(imported).toContainText('Its author is a placeholder from the devkit import, so it reaches no one yet.');
    await expect(imported.getByRole('button', {name: 'See all 2,400 from this import'})).toBeVisible();
    await expectAccessible(page);

    await confirm.click();
    await expect(page.locator('bt-toasts').getByRole('status')).toContainText(
      'Confirmed. The agents of everyone in Payments get it when they touch src/api/** or run pytest.',
    );
    await expect(ben).toHaveCount(0);
    await expect(page.locator('.answer')).toContainText('2,402 lessons in Payments wait for confirmation. The 2 that agents wrote');
    expect(consoleErrors).toEqual([]);
  });

  test('says who confirmed a lesson first, and the row leaves', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `${PAGE}?view=agents`);
    await expect(page.locator('.answer')).toHaveText('3 lessons written by agents match these filters.');
    const cara = page.getByRole('article', {name: 'Cara Lind’s agent wrote · Dec 19'});
    await cara.getByRole('button', {name: 'Confirm lesson'}).click();
    await expect(page.locator('bt-toasts').getByRole('status')).toContainText('Ben Okafor confirmed this at 10:40.');
    await expect(cara).toHaveCount(0);
    await expect(page.locator('.answer')).toHaveText('2 lessons written by agents match these filters.');
  });

  test('confirms a whole import, recounting when lessons arrive', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, PAGE);
    await page.getByRole('article', {name: 'ana@old-mac wrote, imported today'}).first().getByRole('button', {name: 'See all 2,400 from this import'}).click();
    await expect(page).toHaveURL(/view=imported/);
    await expect(page.locator('.answer')).toHaveText('2,400 imported lessons by ana@old-mac match these filters.');
    await expect(page.locator('.setbar')).toContainText('2,400 lessons imported today, all by ana@old-mac, a placeholder from the devkit import.');

    const list = page.getByRole('region', {name: /2,400 lessons/});
    await expect(list.getByRole('article')).toHaveCount(50);
    await expect(list.getByText('and 2,350 more.')).toBeVisible();
    await list.getByRole('button', {name: 'Show 50 more'}).click();
    await expect(list.getByRole('article')).toHaveCount(100);

    await page.getByRole('button', {name: 'Confirm all 2,400…'}).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading')).toHaveText('Confirm 2,400 imported lessons by ana@old-mac?');
    await expect(dialog.getByRole('listitem')).toHaveText([
      'The agents of everyone in Payments (3 people) get each lesson when their work matches its anchors.',
      'Each keeps its author, and the journal records you as the one who confirmed it.',
      'Merging ana@old-mac into a member later changes the author they show, not their confirmation.',
    ]);
    await expect(dialog.getByRole('button', {name: 'Keep them waiting'})).toBeFocused();
    await dialog.getByRole('button', {name: 'Confirm 2,400 lessons'}).click();
    await expect(dialog.getByRole('status')).toHaveText('2,412 lessons match now (12 more arrived). Confirm all 2,412?');
    await expect(dialog.getByRole('heading')).toHaveText('Confirm 2,412 imported lessons by ana@old-mac?');
    await dialog.getByRole('button', {name: 'Confirm 2,412 lessons'}).click();
    await expect(dialog).toBeHidden();
    await expect(page.locator('bt-toasts').getByRole('status')).toContainText('Confirmed 2,412 lessons. The agents in Payments get them from their next call.');
    await expect(page.locator('.answer')).toHaveText('No imported lessons by ana@old-mac match these filters.');
    await page.getByRole('button', {name: 'Show every waiting lesson'}).click();
    await expect(page.locator('.answer')).toHaveText('3 lessons in Payments wait for confirmation. The 3 that agents wrote reach only their authors’ agents.');
  });

  test('lets auditors read what waits without confirming', async ({page, world}) => {
    await world('full', 'ida');
    await signIn(page, PAGE);
    await expect(page.getByText('Contributors and maintainers of Payments confirm lessons.')).toBeVisible();
    await expect(page.getByText('As an auditor you can read what waits; confirming is not part of your role.')).toBeVisible();
    await expect(page.getByRole('article').first()).toBeVisible();
    await expect(page.getByRole('button', {name: 'Confirm lesson'})).toHaveCount(0);
    await expect(page.getByRole('button', {name: /Confirm all/})).toHaveCount(0);
    await expectAccessible(page);
  });

  test('says when nothing waits, and when the lessons cannot load', async ({page, world}) => {
    await world('empty', 'lea');
    await signIn(page, PAGE);
    await expect(page.locator('.answer')).toHaveText('No lessons wait for confirmation in Payments.');
    await expect(page.getByRole('heading', {name: 'When lessons wait here'})).toBeVisible();
    await expect(page.getByText('wait here until a contributor or maintainer of Payments confirms them')).toBeVisible();

    await world('error', 'lea');
    await page.reload();
    const alert = page.getByRole('alert');
    await expect(alert).toContainText('baton could not load the lessons.');
    await expect(alert).toContainText('Nothing changed: waiting lessons still reach only their authors. The page retries in 10 seconds.');
    await expect(page.locator('.answer')).toHaveText('Lessons could not load.');
    await world('full', 'lea');
    await alert.getByRole('button', {name: 'Retry now'}).click();
    await expect(page.locator('.answer')).toContainText('2,403 lessons in Payments wait for confirmation.');
  });
});
