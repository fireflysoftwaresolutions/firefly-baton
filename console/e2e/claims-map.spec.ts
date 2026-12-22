import {createRequire} from 'node:module';
import type {Page} from '@playwright/test';
import {expect, realServer, signIn, test} from './support.ts';

const require = createRequire(import.meta.url);

/**
 * axe on the whole page. A part is named by its name while its pills and its last change are visible text too, so
 * axe's label-in-name heuristic cannot apply to tree items; every other element keeps that rule.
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

  test('answers who holds which part and who waits for it, one card per source', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/eu-fee-launch/claims');
    await expect(page.getByRole('heading', {level: 1, name: 'Claims map'})).toBeVisible();
    await expect(page.locator('.answer')).toHaveText('6 claims in 4 sources; Ben Okafor waits for 3 Fees by country');
    const cards = page.locator('section.card.src');
    await expect(cards.locator('h2')).toHaveText(['Pricing', 'EU fee benchmarks', 'acme-analytics', 'Pricing share', 'acme/fee-engine']);
    await expect(cards.first().locator('.meta')).toHaveText('SharePoint library; claims here are advisory');
    const pricing = page.getByRole('tree', {name: 'Pricing'});
    await expect(pricing.getByRole('treeitem', {name: 'EU fee report.docx'})).toHaveAttribute('aria-expanded', 'true');
    const fees = pricing.getByRole('treeitem', {name: '3 Fees by country'});
    await expect(fees.locator('.pill')).toHaveText(['Lea Park', 'Ben waits']);
    await expect(fees).toHaveAccessibleDescription(/^section of EU fee report\.docx: exclusive, advisory, Lea Park, until 11:41; Ben Okafor waits, 1st/);
    await expect(page.getByRole('tree', {name: 'EU fee benchmarks'}).getByRole('treeitem', {name: 'topic:interchange-caps'}).locator('.pill')).toHaveText('Ana Ruiz, intent');
    await expect(page.getByRole('tree', {name: 'Pricing share'}).getByRole('treeitem', {name: 'drafts/'})).toBeVisible();
    // The stale holder's claim says when it lapses; nothing on the map names a branch.
    await expect(page.getByRole('tree', {name: 'acme/fee-engine'}).getByRole('treeitem', {name: 'caps/'}).locator('.away-tag')).toHaveText('lapses at 10:43');
    await expect(page.locator('main')).not.toContainText('feat/eu-fee-caps');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('opens a part’s claim in the sheet by keyboard, and F6 moves between the trees and the sheet', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/eu-fee-launch/claims');
    const report = page.getByRole('treeitem', {name: 'EU fee report.docx'});
    await report.focus();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    const fees = page.getByRole('treeitem', {name: '3 Fees by country'});
    await expect(fees).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/claim=clm_lea_fees/);
    const sheet = page.getByRole('dialog', {name: '3 Fees by country'});
    await expect(sheet).toBeVisible();
    await expect(sheet.locator('.sheet-head .context')).toHaveText('Section of EU fee report.docx');
    await expect(sheet).toContainText('Held by Lea Park');
    // Focus moves to the sheet's heading; F6 goes on to the first source's tree, and again to the next.
    await expect(sheet.getByRole('heading', {name: '3 Fees by country'})).toBeFocused();
    if (!isMobile) {
      // Beside the map from 1100 px, the map stays usable: F6 cycles the trees and the sheet.
      await page.keyboard.press('F6');
      await expect(fees).toBeFocused();
      await page.keyboard.press('F6');
      await expect(page.getByRole('tree', {name: 'EU fee benchmarks'}).getByRole('treeitem').first()).toBeFocused();
      await sheet.getByRole('heading', {name: '3 Fees by country'}).focus();
    }
    // Escape closes the sheet and returns focus to the part that opened it.
    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    await expect(fees).toBeFocused();
  });

  test('breaks a claim, naming what the waiter asked for and what leaves the handoff', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/payments/claims?node=src_payments:src/api&claim=clm_ana_api');
    await expect(page.locator('.answer')).toHaveText('7 claims in acme/payments; Ben Okafor waits for src/api/users.py');
    const sheet = page.getByRole('dialog', {name: 'src/api/**'});
    await expect(sheet).toContainText('In Ana’s handoff to you, sent at 10:00.');
    await sheet.getByRole('button', {name: 'Break claim…'}).click();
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
    if (isMobile) await page.keyboard.press('Escape');
    await expect(page.getByRole('treeitem', {name: 'users.py'}).locator('.pill')).toHaveText('Ben Okafor');
  });

  test('shows only the parts someone waits for, and finds a part by its name', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/eu-fee-launch/claims');
    await page.getByRole('navigation', {name: 'Show'}).getByRole('link', {name: 'Someone waits'}).click();
    await expect(page).toHaveURL(/show=waiting/);
    await expect(page.locator('section.card.src h2')).toHaveText(['Pricing']);
    await expect(page.getByRole('treeitem')).toHaveCount(2);
    await page.getByRole('navigation', {name: 'Show'}).getByRole('link', {name: 'All parts'}).click();
    await page.getByRole('searchbox', {name: 'Find a part'}).fill('orders');
    await expect(page.locator('section.card.src h2')).toHaveText(['acme-analytics']);
    await expectAccessible(page);
    await page.getByRole('searchbox', {name: 'Find a part'}).press('Enter');
    await expect(page).toHaveURL(/claim=clm_ben_orders_eu/);
    await expect(page.getByRole('dialog', {name: 'sales.orders'})).toBeVisible();
  });

  test('shows the claims over a whole repository above its paths', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/ledger/claims');
    const tree = page.getByRole('tree', {name: 'acme/ledger'});
    const whole = tree.getByRole('treeitem').first();
    await expect(whole.locator('.name .trunc')).toHaveText('All of acme/ledger');
    await expect(whole.locator('.pill')).toHaveText('Lea Park, intent');
    await expect(whole).toHaveAccessibleDescription(/^the whole source: intent, Lea Park/);
  });

  test('says what to do when the map cannot load, nothing is claimed, or the project is not visible', async ({page, world}) => {
    await world('error', 'lea');
    await signIn(page, '/p/acme/eu-fee-launch/claims');
    await expect(page.getByRole('alert')).toContainText('baton could not load the claims map');
    await expect(page.getByRole('alert')).toContainText('Claims still apply, and your agents keep working; only this view is missing.');
    await world('empty', 'lea');
    await page.getByRole('button', {name: 'Retry now'}).click();
    await expect(page.locator('.answer')).toHaveText('Nothing is claimed in EU fee launch right now');
    await expect(page.getByRole('heading', {name: 'How claims get here'})).toBeVisible();
    await world('denied', 'lea');
    await page.reload();
    await expect(page.locator('.answer')).toHaveText('EU fee launch is visible to its team only');
  });
});
