import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Organization, Work types', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds Acme’s own type and playbook.');

  test('a member reads the kinds of work and what a type asks for, read only', async ({page, world, consoleErrors}) => {
    await world('full', 'ben');
    await signIn(page, '/org/work-types');
    await expect(page.getByRole('heading', {level: 1, name: 'Work types'})).toBeVisible();
    await expect(page.locator('.page-head .trail')).toHaveText('Acme organization');
    await expect(page.locator('.page-head .context')).toHaveText('12 kinds of work: 11 built in and 1 of Acme’s');
    await expect(page.getByRole('navigation', {name: 'Types and playbooks'}).getByRole('link', {name: /^Work item types/})).toHaveAttribute('aria-current', 'page');
    await expect(page.locator('bt-banner')).toContainText('You can read every type and playbook');
    const types = page.getByRole('region', {name: 'Work item types'});
    // Acme's own first, then the built-in kinds non-code first, as the playbooks are: Research before Bug.
    await expect(types.locator('.row-item').first()).toContainText('Market brief');
    await expect(types.locator('.row-item').nth(1)).toContainText('Research');
    await expect(types.locator('.row-item').last()).toContainText('Spike');
    // Its template's version has a column of its own; From says whose the type is.
    const brief = types.locator('.row-item').filter({hasText: 'Market brief'});
    await expect(brief.locator('.cell[data-label="Template"]')).toHaveText('Version 1');
    await expect(brief.locator('.cell[data-label="From"]')).toHaveText('Acme');
    await expect(page.locator('main .btn.primary')).toHaveCount(0);
    await expectAccessible(page);
    await types.getByRole('link', {name: 'Research'}).click();
    await expect(page).toHaveURL(/\/org\/work-types\/research$/);
    await expect(page.getByRole('heading', {level: 1, name: 'Research'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('A built-in type, prefix RS, version 1');
    await expect(page.locator('main .card .meta.key')).toHaveText('baton:item-type/research@1');
    await page.getByRole('button', {name: 'Copy the reference baton:item-type/research@1'}).click();
    await expect(page.getByRole('status').filter({hasText: 'baton:item-type/research@1'})).toBeVisible();
    const facts = page.locator('.facts');
    await expect(facts).toContainText('Answer a question from sources, with findings that cite them.');
    await expect(facts).toContainText('A fact check of each finding');
    await expect(page.getByRole('region', {name: 'Versions'})).toContainText('Version 1');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('a playbook lists its steps, who does each and where each outcome leads, and a withdrawn version', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/org/work-types');
    await page.getByRole('navigation', {name: 'Types and playbooks'}).getByRole('link', {name: /^Playbooks/}).click();
    await expect(page).toHaveURL(/\/org\/work-types\/playbooks$/);
    await expect(page.locator('.page-head .context')).toHaveText('7 playbooks: 6 built in and 1 of Acme’s');
    await page.getByRole('region', {name: 'Playbooks'}).getByRole('link', {name: 'Vendor due diligence'}).click();
    await expect(page).toHaveURL(/\/org\/work-types\/playbooks\/org\/vendor-due-diligence$/);
    await expect(page.locator('.page-head .context')).toHaveText('3 steps, for research items; version 1 is withdrawn');
    const steps = page.locator('.steps-list .row-item');
    await expect(steps).toHaveCount(3);
    await expect(steps.nth(1)).toContainText('Changes requested, back to 1. Profile the vendor');
    const versions = page.getByRole('region', {name: 'Versions'});
    await expect(versions.locator('.row-item').nth(1)).toContainText('Withdrawn');
    await expect(versions.locator('.row-item').nth(1)).toContainText('Fixed by version 2 on Dec 20');
    await expectAccessible(page);
  });

  test('the Registry lists every document by its reference, narrows by kind and shows a withdrawn version with its fix', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/org/work-types');
    await page.getByRole('navigation', {name: 'Types and playbooks'}).getByRole('link', {name: 'Registry'}).click();
    await expect(page).toHaveURL(/\/org\/work-types\/registry$/);
    await expect(page.getByRole('heading', {level: 1, name: 'Work types'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('55 definitions: 53 built in and 2 of Acme’s');
    const registry = page.getByRole('region', {name: 'Registry'});
    // The definitions first, Acme's own first in each kind: Market brief leads the item types.
    await expect(registry.locator('.row-item').first()).toContainText('org:item-type/market-brief@1');
    await expect(registry.locator('footer')).toHaveText('Payload schemas are built by baton from its contracts; they change only with a release.');
    await expectAccessible(page);
    await page.getByRole('combobox', {name: 'Kind'}).selectOption({label: 'Playbook'});
    await expect(registry.locator('.row-item').first()).toContainText('org:playbook/vendor-due-diligence@2');
    await expect(registry.locator('footer')).toHaveCount(0);
    await page.getByLabel('Only the latest version').uncheck();
    await expect(registry.locator('.row-item').filter({hasText: 'vendor-due-diligence@1'})).toContainText('Version 1, withdrawn Dec 20, fixed by version 2');
    await registry.getByRole('button', {name: 'Copy the reference org:playbook/vendor-due-diligence@1'}).click();
    await expect(page.getByRole('status').filter({hasText: 'org:playbook/vendor-due-diligence@1'})).toBeVisible();
    await expect(page.locator('main .btn.primary')).toHaveCount(0);
  });

  // AC-273: Lea published version 2 of Research while Omar edited it; his publish keeps his edits and names hers.
  test('keeps an admin’s edits when someone published meanwhile, and publishes them after hers', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The editor’s flow is the same on a phone; it runs once, on desktop.');
    await world('definition-stale', 'omar');
    await signIn(page, '/org/work-types/research/publish');
    const doc = page.locator('textarea#doc');
    await expect(page.locator('#check-state')).toHaveText(/Valid against/);
    const edited = (await doc.inputValue()).replace('"result_kinds": [', '"result_kinds": [\n    "dataset",');
    await doc.fill(edited);
    await page.getByRole('button', {name: 'Review version 2…'}).click();
    const dialog = page.locator('bt-reason-dialog dialog');
    await dialog.getByRole('textbox').fill('Leads asked for the datasets a study reads.');
    await dialog.getByRole('button', {name: 'Publish version 2'}).click();
    const stale = page.locator('bt-banner.stale');
    await expect(stale).toContainText(/Lea Park published version 2 at .+ while you were editing\. Your edits are kept below; check them against version 2, then publish them as version 3\./);
    await expect(doc).toHaveValue(edited);
    await stale.getByRole('button', {name: 'Compare with version 2'}).click();
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Publish version 3 of Research');
    await expect(page.locator('#changes')).toContainText('Removes the done-when criterion “Every source is dated.”.');
    await page.getByRole('button', {name: 'Review version 3…'}).click();
    await dialog.getByRole('textbox').fill('Leads asked for the datasets a study reads.');
    await dialog.getByRole('button', {name: 'Publish version 3'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Published version 3 of Research.'})).toBeVisible();
  });

  // A version a later one fixes may be withdrawn: Acme's Market brief version 2 fixes version 1, which still serves items.
  test('withdraws a version that a later one fixes, naming the fix', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The withdraw dialog is the same on a phone; it runs once, on desktop.');
    await world('definition-withdrawable', 'omar');
    await signIn(page, '/org/work-types/market-brief');
    const versions = page.getByRole('region', {name: 'Versions'});
    await expect(versions.locator('.row-item').first()).toContainText('Current');
    await versions.getByRole('button', {name: 'Withdraw version 1…'}).click();
    const dialog = page.locator('bt-reason-dialog dialog[open]');
    await expect(dialog.getByRole('heading', {level: 1})).toHaveText('Withdraw version 1 of Market brief?');
    await dialog.getByRole('textbox').fill('Version 1 asked the pricing lead to approve every brief.');
    await dialog.getByRole('button', {name: 'Withdraw version 1'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Withdrew version 1'})).toHaveText('Withdrew version 1 of Market brief. Writes are sent to version 2.');
    await expect(versions.locator('.row-item').nth(1)).toContainText('Withdrawn');
  });

  test('the sidebar’s foot leads to the organization, whose place block lists Work types', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const menu = () => (isMobile ? page.getByRole('dialog', {name: 'Menu'}) : page.getByRole('navigation', {name: 'Main'}).first());
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    await menu().getByRole('link', {name: 'Acme Organization'}).click();
    await expect(page).toHaveURL(/\/org\/people$/);
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    await menu().getByRole('region', {name: 'Acme organization'}).getByRole('link', {name: 'Work types'}).click();
    await expect(page).toHaveURL(/\/org\/work-types$/);
    await expect(page).toHaveTitle('Work types · Acme · baton');
  });
});
