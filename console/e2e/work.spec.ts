import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Work board, teams and choosing an organization', () => {
  test.skip(realServer, 'These flows run on the fixture world until the server seeds the same moment.');

  test('shows what is open, who has it and what is in the way, by person', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/eu-fee-launch/work');
    await expect(page.getByRole('heading', {level: 1, name: 'Work'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('12 open items in EU fee launch, 2 with nobody on them');
    await expect(page.locator('.wb-head h3')).toHaveText(['Ready', 'In progress', 'Blocked', 'In review', 'Done']);
    await expect(page.locator('.wip').nth(1)).toHaveClass(/over/);
    await expect(page.locator('.wip').nth(1)).toContainText('of a limit of 3');
    await expect(page.locator('.wb-lane-head').first()).toContainText('Nobody yet');
    await expect(page.locator('.wb-lane-head').filter({hasText: 'Raj Mehta'})).toContainText('away until Jan 6');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('moves a card with the keyboard and confirms it with Undo', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/eu-fee-launch/work');
    const card = page.getByRole('article', {name: 'Interview two DE acquirers'});
    await card.focus();
    await page.keyboard.press('Space');
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('Space');
    await expect(page.getByRole('status').filter({hasText: 'Moved “Interview two DE acquirers”'})).toContainText('In progress is over its limit of 3.');
    await expect(card.locator('xpath=ancestor::*[contains(@class,"wb-col")]')).toHaveAttribute('aria-label', 'In progress, Ana Ruiz');
    await page.getByRole('button', {name: 'Undo'}).click();
    await expect(card.locator('xpath=ancestor::*[contains(@class,"wb-col")]')).toHaveAttribute('aria-label', 'Ready, Ana Ruiz');
  });

  test('refuses to give work someone is doing to another person, and says why in the card', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/eu-fee-launch/work');
    const card = page.getByRole('article', {name: 'EU fee benchmarks'});
    await card.hover();
    await card.getByRole('button', {name: 'Move EU fee benchmarks to…'}).click();
    await page.getByRole('group', {name: 'Move EU fee benchmarks to'}).getByRole('button', {name: 'Ben Okafor'}).click();
    const dialog = page.getByRole('dialog', {name: 'Give “EU fee benchmarks” to Ben Okafor?'});
    await dialog.getByLabel(/^Why, shown to the people it changes/).fill('Ana is out until Thursday; Ben has the numbers.');
    await dialog.getByRole('button', {name: 'Give it to Ben Okafor'}).click();
    await expect(card.locator('.refused')).toHaveText('Ana’s Claude is working on it: ask for a handoff instead.');
    await expect(card.locator('xpath=ancestor::*[contains(@class,"wb-col")]')).toHaveAttribute('aria-label', 'In progress, Ana Ruiz');
  });

  test('lists a team’s people with their agents and room', async ({page, world}) => {
    await page.emulateMedia({reducedMotion: 'reduce'});
    await world('full', 'lea');
    await signIn(page, '/teams');
    await page.getByRole('link', {name: 'Payments'}).click();
    await expect(page.getByRole('heading', {level: 1, name: 'Payments team'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('Led by Lea Park; 4 people and 4 agents, working in 3 projects');
    await page.getByRole('button', {name: 'Ana Ruiz'}).click();
    const sheet = page.getByRole('dialog', {name: 'Ana Ruiz'});
    await expect(sheet).toContainText('Claude Code');
    await expectAccessible(page);
  });

  test('chooses an organization after signing in, and says when a membership is not active', async ({page, world}) => {
    await world('full', 'lea');
    await page.goto('/choose-organization?return_to=%2Fboard');
    await expect(page.getByRole('heading', {level: 1, name: 'Choose an organization'})).toBeVisible();
    await page.getByRole('button', {name: 'Northwind'}).click();
    await expect(page.getByRole('alert')).toContainText('Your membership of Northwind is not active');
    await page.getByRole('button', {name: 'Acme'}).click();
    await page.waitForURL((url) => url.pathname === '/board');
  });
});
