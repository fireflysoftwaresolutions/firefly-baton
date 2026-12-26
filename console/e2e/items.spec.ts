import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Work, as a list', () => {
  test.skip(realServer, 'The work list runs on the fixture world until the server seeds the same moment.');

  test('lists the open work and the backlog with who has it, and sorts it by priority', async ({page, world, isMobile, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work/list');
    await expect(page.getByRole('heading', {level: 1, name: 'Work'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('11 open items and 1 in the backlog in EU fee launch; 2 have nobody on them');
    await expect(page.getByRole('navigation', {name: 'View'}).getByRole('link', {name: 'List'})).toHaveAttribute('aria-current', 'page');
    const table = page.getByRole('table', {name: 'Open work and the backlog in EU fee launch'});
    await expect(table.locator('tbody tr')).toHaveCount(12);
    await expect(table.locator('tbody tr').last()).toContainText('Fee elasticity by segment');
    await expect(table).not.toContainText('Desk research');
    if (isMobile) {
      await expect(table.locator('thead')).toBeHidden();
      const priority = table.locator('tbody tr').first().locator('td[data-label=Priority]');
      expect(await priority.evaluate((cell) => getComputedStyle(cell, '::before').content)).toBe('"Priority"');
      await page.getByLabel('Sort by').selectOption('priority:ascending');
    } else {
      await table.getByRole('button', {name: 'Priority'}).click();
      await expect(table.getByRole('columnheader', {name: 'Priority'})).toHaveAttribute('aria-sort', 'ascending');
    }
    await expect(table.locator('tbody tr').first().locator('td[data-label=Priority]')).toHaveText('High');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('opens from the board’s view=list, finds work by its title or id, and says when nothing matches', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work?view=list&milestone=mst_pricing');
    await expect(page).toHaveURL(/\/projects\/acme\/eu-fee-launch\/work\/list\?milestone=mst_pricing$/);
    await expect(page.locator('.page-head .context')).toHaveText('8 open items match the filters in EU fee launch');
    await page.goto('/projects/acme/eu-fee-launch/work/list');
    const search = page.getByRole('searchbox', {name: 'Find work'});
    await search.fill('volume');
    await expect(page.locator('tbody tr')).toHaveCount(2);
    await search.fill('DAT-ii8w0dmw3vxa');
    await expect(page.locator('tbody tr')).toHaveText([/Fee elasticity by segment/]);
    await search.fill('volumes DE');
    await expect(page.getByRole('heading', {name: 'Nothing open matches “volumes DE”'})).toBeVisible();
    await page.getByRole('button', {name: 'Clear the search'}).click();
    await expect(page.locator('tbody tr')).toHaveCount(12);
  });

  test('adds a work item to the backlog from the list', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work/list');
    await page.getByRole('button', {name: 'Add work item'}).click();
    const dialog = page.getByRole('dialog', {name: 'Add work item to EU fee launch'});
    await dialog.getByLabel('Kind of work').selectOption('analysis');
    await dialog.getByLabel('Title').fill('Volume check for IT');
    await dialog.getByLabel('Question').fill('Which share of IT card volume falls under the new caps?');
    await dialog.getByLabel('Priority').selectOption('high');
    await dialog.getByText('Backlog', {exact: true}).click();
    await dialog.getByRole('button', {name: 'Add work item'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Added Volume check for IT to Backlog.'})).toBeVisible();
    const row = page.locator('tbody tr', {hasText: 'Volume check for IT'});
    await expect(row.locator('td[data-label=Priority]')).toHaveText('High');
    await expect(row.getByRole('link')).toBeFocused();
    await expect(page.locator('.page-head .context')).toHaveText('11 open items and 2 in the backlog in EU fee launch; 3 have nobody on them');
  });

  test('offers agents in Who does it by their person and label, never the person herself in the console or a terminal (D726)', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work/list');
    await page.getByRole('button', {name: 'Add work item'}).click();
    const dialog = page.getByRole('dialog', {name: 'Add work item to EU fee launch'});
    await dialog.getByRole('button', {name: /who does it, change it/}).click();
    const picker = page.getByRole('dialog', {name: 'Who does it'});
    const agents = picker.locator('p.pick-group:text-is("Agents") + .pick-list .opt-row .name');
    await expect(agents.first()).toBeVisible();
    // Lea's console sign-in and her terminal on lea-mbp are Lea herself: no option without an agent's label.
    expect((await agents.allTextContents()).filter((name) => !/ · \S/.test(name))).toEqual([]);
    await expect(picker.locator('.opt-row', {hasText: 'Lea Park ·'})).toHaveText([/Lea Park · Claude Code/, /Lea Park · Claude Cowork/]);
  });

  test('lists the work of a project other than EU fee launch: Payments holds Ana’s Refunds API, as her My work does', async ({page, world}) => {
    await world('full', 'ana');
    await signIn(page, '/projects/acme/payments/work/list');
    await expect(page.locator('.page-head .context')).toHaveText('7 open items and 5 in the backlog in Payments; 8 have nobody on them');
    const table = page.getByRole('table', {name: 'Open work and the backlog in Payments'});
    await expect(table.locator('tbody tr')).toHaveCount(12);
    await expect(table.locator('tbody tr', {hasText: 'Refunds API'})).toContainText('Ana Ruiz');
    await expect(table).not.toContainText('Currency table migration');
  });
});
