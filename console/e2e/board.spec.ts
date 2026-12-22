import {FIXTURE, emitLive, expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Live board', () => {
  test.skip(realServer, 'The board flows run on the fixture world until the server seeds the same moment.');

  test('answers who and which agents work on what in EU fee launch, and what waits for the reader', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/eu-fee-launch');
    await expect(page.getByRole('heading', {level: 1, name: 'Board'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('4 people and 5 agent sessions in EU fee launch');
    const needs = page.getByRole('region', {name: 'Needs you'});
    // The first three asks of the reader's inbox in this project, in the inbox's order (D217: newest first).
    await expect(needs.getByRole('heading', {level: 3})).toHaveText(['Ben waits for 3 Fees by country', 'Approve step 5, desk research', 'Ana asks to take Source review for FR fees']);
    await expect(needs.locator('article > footer .btn')).toHaveText(['Hand it over', 'Review the step', 'Answer']);
    await expect(needs.locator('article').nth(2)).toContainText('“I have the FR sources open already from the benchmarks.”');
    await expect(needs.getByRole('link', {name: '6 more in your inbox'})).toBeVisible();
    // People in someone's way first, then by name; never by activity or output.
    const people = page.getByRole('region', {name: 'People'});
    await expect(people.locator('article > header h3')).toHaveText(['Ben Okafor', 'Lea Park (you)', 'Ana Ruiz', 'Cara Lind']);
    // The holder is amber, and every agent names its person.
    await expect(people.getByRole('button', {name: /^3 Fees by country, section of EU fee report\.docx, exclusive, advisory, held by you/})).toHaveCSS('background-color', 'rgb(255, 179, 74)');
    await expect(people.getByRole('img', {name: 'Codex, working for Ben Okafor'})).toBeVisible();
    await expect(people.getByText('No heartbeat for 9 min; its claim lapses at 10:43')).toBeVisible();
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('offers Connect Claude where Needs you would be to a member with no agent yet, and opens its steps', async ({page, world, consoleErrors}) => {
    await world('full', 'tom');
    await signIn(page, '/board?project=acme/eu-fee-launch');
    await expect(page.getByRole('region', {name: 'People'})).toBeVisible();
    await expect(page.getByRole('region', {name: 'Needs you'})).toHaveCount(0);
    const banner = page.locator('bt-banner').filter({hasText: 'You have no agent in EU fee launch yet'});
    await expect(banner).toContainText('Connect Claude to see this board and take your part of the work from a chat or Cowork. Nothing to install.');
    await expectAccessible(page);
    await banner.getByRole('link', {name: 'Connect Claude'}).click();
    await expect(page).toHaveURL(/\/devices\?connect=claude$/);
    const sheet = page.getByRole('dialog', {name: 'Connect Claude'});
    await expect(sheet).toBeVisible();
    await expect(sheet.locator('bt-command code')).toHaveText([/\/mcp$/, /\/mcp\/all$/]);
    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    await expect(page).toHaveURL(/\/devices$/);
    expect(consoleErrors).toEqual([]);
  });

  test('opens a claim’s details in its popover and a session in a sheet beside the board', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/eu-fee-launch');
    const people = page.getByRole('region', {name: 'People'});
    await people.getByRole('button', {name: /^sales\.orders, dataset, exclusive/}).click();
    const pop = page.getByRole('dialog', {name: 'sales.orders'});
    await expect(pop).toBeVisible();
    await expect(pop.getByRole('definition').nth(1)).toHaveText('Ben Okafor, with Codex on ben-xps');
    await page.keyboard.press('Escape');
    await expect(pop).toBeHidden();
    await people.getByRole('button', {name: /^Codex on ben-xps/}).click();
    const sheet = page.getByRole('dialog', {name: 'Codex on ben-xps'});
    await expect(sheet).toBeVisible();
    await expect(page).toHaveURL(/session=ses_ben_volumes/);
    await expect(sheet.getByRole('definition').filter({hasText: 'acme-analytics'})).toHaveText('acme-analytics › sales.orders');
    if (!isMobile) await expect(page.locator('main')).toHaveCSS('margin-right', '440px');
    await sheet.getByRole('button', {name: 'Close'}).click();
    await expect(sheet).toBeHidden();
  });

  test('moves between session rows with the arrow keys', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/eu-fee-launch');
    const rows = page.getByRole('region', {name: 'People'}).locator('.row-link');
    await rows.first().focus();
    await page.keyboard.press('ArrowDown');
    await expect(rows.nth(1)).toBeFocused();
    await page.keyboard.press('End');
    await expect(rows.last()).toBeFocused();
  });

  test('updates in place when the live stream says a session changed', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/eu-fee-launch');
    await expect(page.locator('.top .live')).toHaveText('Live');
    await page.request.post(`${FIXTURE}/__fixture/reset`, {data: {scenario: 'empty', reader: 'lea'}});
    await emitLive(page, 'session.ended', 'session:ses_ana_claude', 'prj_eu_fee_launch');
    await expect(page.locator('.page-head .context')).toHaveText('No one is working in EU fee launch right now');
    await expect(page.getByRole('heading', {name: 'How sessions get here'})).toBeVisible();
  });

  test('says what to do when the board cannot load', async ({page, world}) => {
    await world('error', 'lea');
    await signIn(page, '/board?project=acme/eu-fee-launch');
    await expect(page.getByRole('alert')).toContainText('baton could not load the board');
    await expect(page.getByRole('alert')).toContainText('Your agents keep working. The board tries again in 10 seconds.');
    await world('empty', 'lea');
    await page.getByRole('button', {name: 'Retry now'}).click();
    await expect(page.getByRole('heading', {name: 'How sessions get here'})).toBeVisible();
  });

  test('names the All projects scope as a filter an admin can remove', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/board');
    const applied = page.getByRole('group', {name: 'Filters on'});
    await expect(applied).toContainText('Project: All projects');
    await applied.getByRole('button', {name: 'Remove the filter Project: All projects'}).click();
    // The switcher's project is the reader's first: EU fee launch.
    await expect(page).toHaveURL(/project=acme%2Feu-fee-launch|project=acme\/eu-fee-launch/);
    await expect(page.locator('.page-head .context')).toContainText('EU fee launch');
  });

  test('shows a past moment with the time control, and nothing can be changed', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/eu-fee-launch');
    const control = page.getByRole('button', {name: 'Show a past moment, now showing the present'});
    await control.click();
    const panel = page.getByRole('dialog', {name: 'Show a past moment'});
    await expect(panel).toBeVisible();
    await panel.getByRole('button', {name: 'Yesterday at 17:00'}).click();
    await expect(page).toHaveURL(/as_of=/);
    await expect(page.getByRole('region', {name: 'Past moment'})).toContainText('nothing here can be changed');
    await expect(page.getByRole('region', {name: 'Needs you'})).toHaveCount(0);
    await page.getByRole('region', {name: 'Past moment'}).getByRole('button', {name: 'Back to now'}).click();
    await expect(page).not.toHaveURL(/as_of=/);
    await expect(page.getByRole('heading', {level: 1, name: 'Board'})).toBeFocused();
  });

  test('keeps the header inside a phone screen while the inbox count shows', async ({page, world}, info) => {
    test.skip(info.project.name !== 'phone', 'The header changes below 760 px.');
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/eu-fee-launch');
    const header = page.getByRole('banner');
    await expect(header.getByRole('link', {name: /^Inbox, \d+ waiting$/})).toBeInViewport({ratio: 1});
    await expect(header.getByRole('button', {name: 'Lea Park, person menu'})).toBeInViewport({ratio: 1});
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()?.width);
  });
});
