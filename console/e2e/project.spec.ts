import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Project overview', () => {
  test.skip(realServer, 'The overview flows run on the fixture world until the server seeds the same moment.');

  test('describes a project without a repository by its documents, folder and dataset', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/fee-pricing');
    await expect(page.getByRole('heading', {level: 1, name: 'Overview'})).toBeVisible();
    await expect(page.locator('.answer')).toContainText('Milestone EU pricing proposal');
    const records = page.getByRole('region', {name: 'From the records'});
    await expect(records).toContainText('Pricing (all of it)');
    await expect(records).toContainText('Pricing share (all of it)');
    await expect(records).toContainText('sales.orders (all of it)');
    await expect(records).not.toContainText(/branch|commit|repository/i);
  });

  test('answers what the project is and where it stands, with its handoff note as a document', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments');
    await expect(page.getByRole('heading', {level: 1, name: 'Overview'})).toBeVisible();
    await expect(page.locator('.answer')).toHaveText('Owned by the Payments team. Milestone Relay, due Jan 30 (in 40 days).');
    await expect(page.locator('.sub-line')).toContainText('sessions live now');
    const note = page.getByRole('region', {name: 'Handoff note'});
    await expect(note.getByRole('heading', {level: 3})).toHaveText(['Purpose', 'Current state', 'Decisions and gotchas', 'Links']);
    await expect(note.locator('#current-state')).toBeVisible();
    await expect(note).toContainText('No links written yet.');
    await expect(page.getByRole('region', {name: 'Latest status'})).toContainText('export paging returns a cursor on every list.');
    await expectAccessible(page);
  });

  test('opens the board and the work items from the overview', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments');
    await page.getByRole('link', {name: 'All work items'}).click();
    await expect(page).toHaveURL(/\/p\/acme\/payments\/items$/);
    await expect(page.getByRole('heading', {level: 1, name: 'Work items'})).toBeVisible();
  });

  test('says when the project is visible to its team only', async ({page, world}) => {
    await world('denied', 'lea');
    await signIn(page, '/p/acme/payments');
    await expect(page.locator('.answer')).toHaveText('Payments is visible to its team only.');
  });
});
