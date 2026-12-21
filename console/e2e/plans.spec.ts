import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Plans', () => {
  test.skip(realServer, 'The plan flows run on the fixture world until the server seeds the same moment.');

  test('reads a plan with its outline, its approval in words and its revisions', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/plans');
    await expect(page.locator('.answer')).toHaveText('4 plans in Payments: 1 approved, 1 draft, 1 superseded and 1 doc.');
    if (isMobile) await page.getByRole('link', {name: /Refunds redesign/}).click();
    await expect(page.getByRole('heading', {level: 2, name: 'Refunds redesign'})).toBeVisible();
    await expect(page.locator('.approval')).toHaveText('Approved at version 4 by Lea Park. Version 5 changed the body, so it is a draft again.');
    const outline = page.getByRole('navigation', {name: 'Outline'});
    if (isMobile) {
      // On a phone the outline starts closed, so the plan's text comes first.
      await expect(outline.getByRole('link').first()).toBeHidden();
      await outline.getByText(/^Outline, \d+ sections$/).click();
    }
    await expect(outline.getByRole('link')).toContainText(['Refunds redesign', 'Summary', 'Requirements']);
    const table = page.getByRole('region', {name: 'Currencies table'});
    await expect(table).toBeVisible();
    // The plan never makes the page scroll sideways: only tables and code blocks scroll, inside their own box.
    const wider = await page.evaluate(() =>
      [...document.querySelectorAll('main *')]
        .filter((element) => element.getBoundingClientRect().right > document.documentElement.clientWidth + 1 && !element.closest('.wide'))
        .map((element) => `${element.tagName.toLowerCase()}.${element.className}`),
    );
    expect(wider).toEqual([]);
    await expectAccessible(page);
  });

  test('shows an older version read only, then comes back to the current one', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/plans/P-ii8hmdz02jjq');
    await expect(page).toHaveTitle('Refunds redesign · baton');
    await page.getByRole('link', {name: 'Show version 4'}).click();
    await expect(page).toHaveURL(/version=4/);
    await expect(page.getByText('You are reading version 4, read only.')).toBeVisible();
    await expect(page.locator('.reader')).not.toContainText('R4.5');
    await page.getByRole('link', {name: 'Read version 5'}).click();
    await expect(page.locator('.reader')).toContainText('R4.5 Partial refunds are allowed');
  });

  test('warns when a body changed outside a revision', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/plans/P-ii8hy6i0cnzb');
    await expect(page.getByText('The body devkit sent does not match version 2’s hash.')).toBeVisible();
  });

  test('traces a requirement from the plan body', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/plans/P-ii8hmdz02jjq');
    await page.getByRole('link', {name: 'Trace R4.3'}).click();
    await expect(page).toHaveURL(/\/trace\?from=plan(%3A|:)P-ii8hmdz02jjq%23R4\.3/);
  });
});
