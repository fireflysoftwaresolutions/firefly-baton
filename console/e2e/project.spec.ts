import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

const BASE = '/p/acme/eu-fee-launch';

test.describe('Project pages', () => {
  test.skip(realServer, 'The project flows run on the fixture world until the server seeds the same moment.');

  test('the overview answers where EU fee launch stands, with no branch and no primary action', async ({page, world, consoleErrors}) => {
    void consoleErrors;
    await world('full', 'lea');
    await signIn(page, BASE);
    await expect(page.getByRole('heading', {level: 1, name: 'EU fee launch'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('The Payments team’s project, active, due dates in Madrid time');
    await expect(page.getByRole('navigation', {name: 'Project'}).getByRole('link', {name: 'Overview'})).toHaveAttribute('aria-current', 'page');
    await expect(page.locator('.milestones .row-item').first()).toContainText('2 of 10 done');
    await expect(page.locator('.who-list .row-item').first()).toContainText('Nobody yet');
    await expect(page.getByRole('region', {name: 'At risk'})).toContainText('In progress holds 4, over its limit of 3.');
    await expect(page.getByRole('region', {name: 'Where the work lives'})).toContainText('SharePoint library');
    await expect(page.locator('main')).not.toContainText(/branch/i);
    await expect(page.locator('.page-head .btn.primary')).toHaveCount(0);
    await expectAccessible(page);
  });

  test('a maintainer adds a milestone and is asked why before closing one with open items', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `${BASE}/milestones`);
    await expect(page.locator('.page-head .context')).toHaveText('2 open milestones, the next due Jan 15 in Madrid time');
    await page.getByRole('button', {name: 'Add a milestone'}).click();
    const add = page.getByRole('dialog', {name: 'Add a milestone to EU fee launch'});
    await add.getByLabel('Name').fill('Public launch, phase 2');
    await add.getByRole('button', {name: 'Add milestone'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Added Public launch, phase 2.'})).toBeVisible();
    await page.getByRole('button', {name: 'Pricing proposal'}).click();
    await page.getByRole('dialog', {name: 'Pricing proposal'}).getByRole('button', {name: 'Close milestone…'}).click();
    const close = page.getByRole('dialog', {name: /^Close Pricing proposal with \d+ items still open\?$/});
    await expect(close).toContainText('Its watchers are told, with your reason.');
    await close.getByLabel('Why, naming the open items').fill('The board decided on Jan 14; the open items move to Public launch.');
    await close.getByRole('button', {name: 'Close milestone'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Closed Pricing proposal.'})).toBeVisible();
    await expectAccessible(page);
  });

  test('members say where each role comes from, and a maintainer grants one with a reason', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `${BASE}/members`);
    const rows = page.locator('.members-list .row-item');
    await expect(rows.filter({hasText: 'Cara Lind'})).toContainText('Grant by Lea Park on Dec 3');
    await expect(rows.filter({hasText: 'Lea Park (you)'})).toContainText('Lead of the Payments team');
    await page.getByRole('button', {name: 'Grant a role'}).click();
    const grant = page.getByRole('dialog', {name: 'Grant a role in EU fee launch'});
    await grant.getByLabel('Person').selectOption({label: 'Ida Novak'});
    await grant.getByLabel('Why, shown to them and in the journal').fill('Audits the fee schedule before the board.');
    await grant.getByRole('button', {name: 'Grant the role'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Granted. Ida Novak is told.'})).toBeVisible();
    await expect(rows.filter({hasText: 'Ida Novak'})).toContainText('Grant by Lea Park');
  });

  test('sources say what each is and what in it is claimed now, and how to add one', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `${BASE}/sources`);
    const rows = page.locator('.sources-list .row-item');
    await expect(rows.filter({hasText: 'Pricing'}).first()).toContainText('2 sections of EU fee report.docx');
    await expect(rows.filter({hasText: 'EU fee benchmarks'})).toContainText('Research corpus, version 3');
    await expect(rows.filter({hasText: 'acme/fee-engine'})).toContainText('GitHub repository');
    await page.getByRole('button', {name: 'Add a source'}).click();
    const sheet = page.getByRole('dialog', {name: 'Add a source'});
    await sheet.getByText('A dataset').click();
    await expect(sheet.locator('bt-command')).toContainText('baton source bind --project acme/eu-fee-launch bigquery://acme-analytics/sales');
    await expectAccessible(page);
  });

  test('settings show what changed in the save bar, and archiving is refused while work is live', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `${BASE}/settings`);
    const inProgress = page.getByRole('group', {name: 'Work board limits'}).getByLabel('In progress');
    await inProgress.fill('4');
    const bar = page.getByRole('region', {name: 'Unsaved changes'});
    await expect(bar).toContainText('You changed the In progress limit from 3 to 4.');
    await bar.getByRole('button', {name: 'Save changes'}).click();
    const saved = page.getByRole('status').filter({hasText: 'Saved.'});
    await expect(saved).toBeVisible();
    await expect(bar).toBeHidden();
    // The toast pauses while the pointer rests on it (it appeared under Save); move away so it leaves.
    await page.mouse.move(1, 1);
    await expect(page.locator('.toast')).toHaveCount(0, {timeout: 10_000});

    await page.getByRole('button', {name: 'Archive EU fee launch…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Archive EU fee launch?'});
    await dialog.getByLabel('Why').fill('Launch moved to Q2; keeping the study as it was.');
    await dialog.getByRole('button', {name: 'Archive the project'}).click();
    await expect(dialog.getByRole('alert')).toContainText(/Not yet: \d+ things are live here/);
    await expect(dialog).toContainText('Lea Park’s claims on 2 Market size and 3 Fees by country');
    await expect(dialog).toContainText('The lock on EU fee benchmarks');
    await expect(dialog.getByRole('link', {name: 'Open the live board'})).toBeVisible();
  });

  test('a contributor reads the settings without changing them', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, `${BASE}/settings`);
    await expect(page.locator('.page-head .context')).toContainText('change');
    await expect(page.locator('form.settings').getByLabel('Name', {exact: true})).toBeDisabled();
    await expect(page.getByRole('button', {name: /^Archive/})).toHaveCount(0);
  });
});
