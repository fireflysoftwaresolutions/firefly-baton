import type {Page} from '@playwright/test';
import {expect, signIn, test} from './support.ts';

/**
 * The three journeys of the module design (console.md, Information architecture), each walked in its budget of 3
 * screens: the Inbox, the module, and the action's dialog or sheet. On a phone the sidebar is the menu sheet, which
 * adds one tap to a journey that changes module.
 */

/** Opens a link of the sidebar's zones: from the sidebar on a desktop, from the menu sheet on a phone. */
async function openFromSidebar(page: Page, isMobile: boolean, zone: string, link: string): Promise<void> {
  if (isMobile) {
    await page.getByRole('button', {name: 'Open the menu'}).click();
    const sheet = page.getByRole('dialog', {name: 'Menu'});
    await sheet.getByRole('region', {name: zone}).getByRole('link', {name: link, exact: true}).click();
  } else {
    await page.getByRole('navigation', {name: 'Main'}).first().getByRole('region', {name: zone}).getByRole('link', {name: link, exact: true}).click();
  }
}

test.describe('Journeys', () => {
  test('on a phone the menu opens as a drawer, with the page still in view beside it', async ({page, world, isMobile}) => {
    test.skip(!isMobile, 'Only a phone has the menu.');
    await world('full', 'lea');
    await signIn(page, '/inbox');
    await page.getByRole('button', {name: 'Open the menu'}).click();
    const drawer = page.getByRole('dialog', {name: 'Menu'});
    await expect(drawer).toBeVisible();
    const box = (await drawer.boundingBox())!;
    expect(box.x).toBe(0);
    expect(box.width).toBeLessThanOrEqual(300);
    // Every link of the menu is a 44 px touch target.
    const heights = await drawer.getByRole('link').evaluateAll((links) => links.filter((link) => link.getClientRects().length).map((link) => Math.round(link.getBoundingClientRect().height)));
    expect(heights.length).toBeGreaterThan(5);
    expect(heights.filter((height) => height < 44)).toEqual([]);
  });

  test('a lead gives a step to someone else: Inbox, Work, Give to…', async ({page, world, isMobile}) => {
    await world('full', 'lea', ['F-ii8w0fqy8nb2']);
    await signIn(page, '/inbox');
    await expect(page.getByRole('heading', {level: 1, name: 'Inbox'})).toBeVisible();
    await expect(page).toHaveTitle('Inbox · baton');
    // The place block shows Lea's team's project from the first paint.
    await openFromSidebar(page, isMobile, 'Project EU fee launch', 'Work');
    await expect(page).toHaveURL(/\/projects\/acme\/eu-fee-launch\/work$/);
    await expect(page.getByRole('heading', {level: 1, name: 'Work'})).toBeVisible();
    await expect(page.getByRole('navigation', {name: 'Breadcrumbs'}).getByRole('link', {name: 'EU fee launch'})).toBeVisible();
    await expect(page).toHaveTitle('Work · EU fee launch · baton');
    // Give to… on the card, always shown.
    await page.getByRole('button', {name: 'Give Fee cap tests for DE and NL to…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Give Fee cap tests for DE and NL to…'});
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole('group', {name: 'People'})).toBeVisible();
    await expect(dialog.getByRole('radio', {name: /^Raj Mehta, Has it now/})).toBeDisabled();
    await dialog.getByRole('radio', {name: /^Cara Lind,/}).check();
    await expect(dialog.locator('.consequences li').last()).toHaveText(/^Cara Lind finds it in the inbox\. Cara has \d+ of \d+ open, \d+ after this\.$/);
    await dialog.getByRole('textbox').fill('Raj is away until Jan 6 and the tests are due Jan 12.');
    await dialog.getByRole('button', {name: 'Give it to Cara'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Given to Cara Lind.'})).toBeVisible();
  });

  test('a person hands work over from the Inbox: Inbox, the request, Hand it over…', async ({page, world}) => {
    await world('full', 'lea', ['inb_request']);
    await signIn(page, '/inbox');
    const waiting = page.getByRole('region', {name: 'Waiting for you'});
    await waiting.getByRole('link', {name: /Cara waits for src\/ledger\/export\.py/}).click();
    const detail = page.locator('dialog.sheet');
    await expect(detail.getByRole('heading', {name: 'Cara Lind asks for src/ledger/export.py'})).toBeVisible();
    await detail.getByRole('button', {name: 'Hand it over…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Hand src/ledger/export.py to Cara Lind?'});
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', {name: 'Hand it over'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Handed over.'})).toBeVisible();
  });

  test('an admin connects an agent on a computer: Inbox, My agents, Connect on a computer', async ({page, world, isMobile}) => {
    await world('full', 'omar');
    await signIn(page, '/inbox');
    await openFromSidebar(page, isMobile, 'You', 'My agents');
    await expect(page).toHaveURL(/\/my-agents$/);
    await expect(page.getByRole('heading', {level: 1, name: 'My agents'})).toBeVisible();
    await expect(page).toHaveTitle('My agents · baton');
    // Two equal choices, chats first (D262).
    const actions = page.locator('.page-head .page-actions .btn');
    await expect(actions).toHaveText(['Connect in your chats', 'Connect on a computer']);
    await page.getByRole('button', {name: 'Connect on a computer'}).first().click();
    const sheet = page.getByRole('dialog', {name: 'Connect an agent'});
    await expect(sheet).toBeVisible();
    await expect(sheet.getByRole('radio', {name: /^On a computer/})).toBeChecked();
    // The command names this server, which a new computer does not know yet.
    await expect(sheet.locator('bt-command code')).toHaveText(`baton login --url ${new URL(page.url()).origin}`);
  });
});
