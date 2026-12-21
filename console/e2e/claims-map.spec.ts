import {createRequire} from 'node:module';
import type {Page} from '@playwright/test';
import {expect, realServer, signIn, test} from './support.ts';

const require = createRequire(import.meta.url);

/**
 * axe on the whole page. A tree item is named by its file name while its batons and its open branch are visible
 * text too, so axe's label-in-name heuristic cannot apply to tree items; every other element keeps that rule.
 */
async function expectAccessible(page: Page): Promise<void> {
  await page.addScriptTag({path: require.resolve('axe-core/axe.min.js')});
  const violations = await page.evaluate(async () => {
    const axe = (window as unknown as {axe: {run: (context: unknown, options: unknown) => Promise<{violations: {id: string; nodes: {target: string[]}[]}[]}>}}).axe;
    const tags = {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']};
    const all = await axe.run(document, {runOnly: tags, rules: {'label-content-name-mismatch': {enabled: false}}});
    const names = await axe.run({include: [document], exclude: [['[role=treeitem]']]}, {runOnly: ['label-content-name-mismatch']});
    return [...all.violations, ...names.violations].flatMap((violation) => violation.nodes.map((node) => `${violation.id} at ${node.target.join(' ')}`));
  });
  expect(violations).toEqual([]);
}

test.describe('Claims map', () => {
  test.skip(realServer, 'The claims map flows run on the fixture world until the server seeds the same moment.');

  test('answers who holds what and who waits for it, with batons in the tree', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/claims');
    await expect(page.getByRole('heading', {level: 1, name: 'Claims map'})).toBeVisible();
    await expect(page.locator('.answer')).toHaveText('7 claims in Payments. 1 has someone waiting: Ben Okafor waits for src/api/users.py.');
    const tree = page.getByRole('tree', {name: 'Paths in github.com/acme/payments'});
    await expect(tree.getByRole('treeitem', {name: 'api/'})).toHaveAttribute('aria-expanded', 'true');
    await expect(tree.getByRole('treeitem', {name: 'users.py'})).toHaveAccessibleDescription(/users\.py, file, 1 claim: waiting, Ben Okafor/);
    const shared = tree.getByRole('treeitem', {name: 'architecture.md'}).locator('.baton');
    await expect(shared).toHaveCount(1);
    await expect(shared).toContainText('2 holders');
    // A bar that shows a pattern names its holder; a shared claim names its holders once.
    await expect(tree.getByRole('treeitem', {name: 'api/'}).locator('bt-claim-bar .meta').first()).toHaveText(/^Exclusive\s*·[\s,]*Ana\b/);
    await expect(tree.getByRole('treeitem', {name: 'architecture.md'}).locator('bt-claim-bar .meta').first()).toHaveText(/^Shared\s*·[\s,]*(Ben, Lea|Lea, Ben)\b/);
    // Directories without claims below them stay closed.
    await expect(tree.getByRole('treeitem', {name: 'migrations/'})).toHaveAttribute('aria-expanded', 'false');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('opens a claim from the tree by keyboard, beside the tree on wide screens and as a sheet on phones', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/claims');
    const api = page.getByRole('treeitem', {name: 'api/'});
    await page.getByRole('treeitem', {name: 'src/', exact: true}).focus();
    await page.keyboard.press('ArrowDown');
    await expect(api).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/claim=clm_ana_api/);
    if (isMobile) {
      const sheet = page.getByRole('dialog', {name: 'src/api/**'});
      await expect(sheet).toBeVisible();
      await expect(sheet).toContainText('In Ana’s handoff to you, sent at 10:00.');
    } else {
      const pane = page.locator('section.pane');
      await expect(pane.getByRole('heading', {name: 'src/api/**'})).toBeVisible();
      await expect(pane).toContainText('In Ana’s handoff to you, sent at 10:00.');
      await expect(api).toBeFocused();
      await page.keyboard.press('F6');
      await expect(pane.getByRole('heading', {name: 'src/api/**'})).toBeFocused();
      await page.keyboard.press('F6');
      await expect(api).toBeFocused();
    }
  });

  test('breaks a claim, naming what the waiter asked for and what leaves the handoff', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/claims?node=src/api&claim=clm_ana_api');
    const container = isMobile ? page.getByRole('dialog', {name: 'src/api/**'}) : page.locator('section.pane');
    await container.getByRole('button', {name: 'Break claim…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Break Ana Ruiz’s claim on src/api/**?'});
    await expect(dialog.locator('.consequences li')).toHaveText([
      'Ana’s fencing token 70 stops working at once. Payments warns on conflicts (advise), so Ana’s next edit there gets a warning.',
      'Ana’s files are not changed; only the claim ends.',
      'Ben Okafor, 1st of 1 waiting, gets src/api/users.py right away.',
      'It leaves Ana’s handoff to you, which then carries only docs/refunds.md.',
      'Ana is told in the inbox and at the session’s next call, with your reason.',
    ]);
    await dialog.getByLabel(/^Reason/).fill('Ana is out today and Ben needs the refund handler.');
    await dialog.getByLabel('Break it even though Ana’s session is active').check();
    await dialog.getByRole('button', {name: 'Break claim'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Claim broken.'})).toHaveText('Claim broken. Ben Okafor holds src/api/users.py now.');
    if (!isMobile) await expect(page.getByRole('treeitem', {name: 'api/'})).toBeFocused();
    await expect(page.getByRole('treeitem', {name: 'users.py'})).toHaveAccessibleDescription(/exclusive, Ben Okafor/);
  });

  test('finds a path as the reader types, shows only waiting claims, and lists claims as a table', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/claims');
    await page.getByRole('searchbox', {name: 'Find a path'}).fill('export');
    await expect(page.getByRole('treeitem')).toHaveCount(3);
    await page.getByRole('searchbox', {name: 'Find a path'}).press('Enter');
    await expect(page).toHaveURL(/node=src%2Fledger%2Fexport\.py|node=src\/ledger\/export\.py/);
    if (isMobile) {
      // On a phone the claim opens as a sheet over the map; close it to go on.
      await expect(page.getByRole('dialog', {name: 'src/ledger/export.py'})).toBeVisible();
      await page.keyboard.press('Escape');
    }
    await page.getByRole('searchbox', {name: 'Find a path'}).fill('');
    await page.getByRole('group', {name: 'Show'}).getByRole('button', {name: 'Waiting'}).click();
    await expect(page.getByRole('treeitem', {name: 'users.py'})).toBeVisible();
    await expect(page.getByRole('treeitem', {name: 'architecture.md'})).toHaveCount(0);
    await page.getByRole('button', {name: 'Claims table'}).click();
    const table = page.getByRole('table', {name: 'Claims in Payments, github.com/acme/payments'});
    await expect(table).toBeVisible();
    if (isMobile) {
      // On a phone the header row is gone; Sort by takes its place.
      await page.getByLabel('Sort by').selectOption('holder');
      await expect(table.locator('tbody tr').first().locator('[data-label=Holder]')).toContainText('Ana Ruiz');
    } else {
      await table.getByRole('button', {name: 'Holder'}).click();
      await expect(table.getByRole('columnheader', {name: 'Holder'})).toHaveAttribute('aria-sort', 'ascending');
    }
    await expectAccessible(page);
  });

  test('says which other source has the claims when this one has none', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/claims?source=src_payments_docs');
    await expect(page.locator('.answer')).toHaveText('No claims in github.com/acme/payments-docs. 7 claims in github.com/acme/payments.');
    await page.getByRole('button', {name: 'Show github.com/acme/payments'}).click();
    await expect(page.locator('.answer')).toHaveText(/^7 claims in Payments\./);
  });

  test('says what to do when the map cannot load, is empty, or the project is not visible', async ({page, world}) => {
    await world('error', 'lea');
    await signIn(page, '/p/acme/payments/claims');
    await expect(page.getByRole('alert')).toContainText('baton could not load the claims map. Your agents keep working; the map retries in 10 seconds.');
    await world('empty', 'lea');
    await page.getByRole('button', {name: 'Retry now'}).click();
    await expect(page.locator('.answer')).toHaveText('No claims and no recent edits in Payments.');
    await world('denied', 'lea');
    await page.reload();
    await expect(page.locator('.answer')).toHaveText('Payments is visible to its team only.');
  });
});
