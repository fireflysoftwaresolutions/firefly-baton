import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Types and playbooks', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds Acme’s own type and playbook.');

  test('a member reads the kinds of work and what a type asks for, read only', async ({page, world, consoleErrors}) => {
    await world('full', 'ben');
    await signIn(page, '/definitions');
    await expect(page.getByRole('heading', {level: 1, name: 'Types and playbooks'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('12 kinds of work: 11 built in and 1 of Acme’s');
    await expect(page.getByRole('navigation', {name: 'Types and playbooks'}).getByRole('link', {name: /^Work item types/})).toHaveAttribute('aria-current', 'page');
    await expect(page.locator('bt-banner')).toContainText('You can read every type and playbook');
    const types = page.getByRole('region', {name: 'Work item types'});
    await expect(types.locator('.row-item').first()).toContainText('Analysis');
    await expect(types.locator('.row-item').filter({hasText: 'Market brief'})).toContainText('Acme, version 1');
    await expect(page.locator('main .btn.primary')).toHaveCount(0);
    await expectAccessible(page);
    await types.getByRole('link', {name: 'Research'}).click();
    await expect(page).toHaveURL(/\/definitions\/types\/research$/);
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
    await signIn(page, '/definitions');
    await page.getByRole('navigation', {name: 'Types and playbooks'}).getByRole('link', {name: /^Playbooks/}).click();
    await expect(page).toHaveURL(/\/definitions\/playbooks$/);
    await expect(page.locator('.page-head .context')).toHaveText('7 playbooks: 6 built in and 1 of Acme’s');
    await page.getByRole('region', {name: 'Playbooks'}).getByRole('link', {name: 'Vendor due diligence'}).click();
    await expect(page).toHaveURL(/\/definitions\/playbooks\/org\/vendor-due-diligence$/);
    await expect(page.locator('.page-head .context')).toHaveText('3 steps, for research items; version 1 is withdrawn');
    const steps = page.locator('.steps-list .row-item');
    await expect(steps).toHaveCount(3);
    await expect(steps.nth(1)).toContainText('Changes requested, back to 1. Profile the vendor');
    const versions = page.getByRole('region', {name: 'Versions'});
    await expect(versions.locator('.row-item').nth(1)).toContainText('Withdrawn');
    await expect(versions.locator('.row-item').nth(1)).toContainText('Fixed by version 2 on Dec 20');
    await expectAccessible(page);
  });

  test('the organization’s navigation leads to it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/board');
    const nav = page.getByRole('navigation', {name: 'Main'});
    if (!(await nav.isVisible())) await page.getByRole('button', {name: /menu/i}).first().click();
    await page.getByRole('link', {name: 'Types and playbooks'}).click();
    await expect(page).toHaveURL(/\/definitions$/);
  });
});
