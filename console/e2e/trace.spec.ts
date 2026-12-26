import {createRequire} from 'node:module';
import type {Page} from '@playwright/test';
import {expect, realServer, settled, signIn, test} from './support.ts';

const require = createRequire(import.meta.url);

/**
 * axe on the whole page. A record of the trace is named by its label while its link word, its chips and "Trace from
 * here" are visible text too, so axe's label-in-name heuristic cannot apply to tree items; every other element
 * keeps that rule.
 */
async function expectAccessible(page: Page): Promise<void> {
  await settled(page);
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

test.describe('History', () => {
  test.skip(realServer, 'The trace flows run on the fixture world until the server seeds the same moment.');

  test('starts from a result and says what it is built on, each finding with its mark', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/history');
    // History opens on the results, newest first, never on an explanation (finding 14).
    await expect(page.getByRole('heading', {level: 1, name: 'History'})).toBeVisible();
    await expect(page.locator('.answer')).toHaveText(/^\d+ results across Acme in the last 14 days$/);
    await expect(page.locator('.results-list .row-item').first()).toContainText('sales.orders, version 13');
    await page.getByRole('searchbox', {name: 'Look up a result, a document, a dataset version or a commit'}).fill('DLV-ii8vx3n5p7rs');
    await page.getByRole('button', {name: 'Look up', exact: true}).click();
    await expect(page).toHaveURL(/from=item(%3A|:)DLV-ii8vx3n5p7rs/);
    await expect(page.locator('.answer')).toHaveText('Work item EU fee report is built on 3 findings by Ana Ruiz and 1 result by Ben Okafor.');
    const tree = page.getByRole('tree', {name: 'EU fee report and what it links to'});
    await expect(tree.getByRole('treeitem', {name: 'DE fees, by Ana Ruiz · Claude'}).locator('bt-state-chip').first()).toHaveText('Source changed');
    await expect(tree.getByRole('treeitem', {name: 'FR fees, by Ana Ruiz · Claude'}).locator('bt-state-chip').first()).toHaveText('Source missing');
    await expect(tree.getByRole('treeitem', {name: 'Analysis EU fee volumes, by Ben Okafor · Codex'})).toHaveAccessibleDescription(/^used, Result, Input changed since the analysis/);
    await expect(tree.getByRole('treeitem', {name: 'sales.orders v12, 1,180,442 rows'})).toBeVisible();
    await expect(tree.getByRole('treeitem', {name: 'example.org/eu-fees/de, retrieved Dec 19'})).toBeVisible();
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('says which run step recorded a result and opens the run at that step', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/history?from=result:res_01jfb0q4z6x8n2m4k6h8g0f2de');
    const line = page.locator('.run-line');
    await expect(line).toContainText('Recorded in step 5, Extract findings with citations, of EU fee benchmarks’ run');
    await line.getByRole('link', {name: 'Open the run at step 5'}).click();
    await expect(page).toHaveURL(/\/runs\/run_01jfb0q4z6x8n2m4k6h8g0f2b1\?step=5$/);
    await expect(page.locator('#step-5 > details > summary')).toBeFocused();
    expect(consoleErrors).toEqual([]);
  });

  test('names a commit’s chain in one sentence, shows a record reached twice once, and follows more links', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/history?from=commit:c3d4e5f');
    await expect(page.locator('.answer')).toHaveText(
      'Commit c3d4e5f on feat/refunds came from item T-ihu5cyodam75 “Refunds API”, made by Ana Ruiz with Claude Code on ana-mbp, and was approved by Lea Park.',
    );
    const repeat = page.getByRole('treeitem').filter({has: page.locator(':scope > .node .chip', {hasText: 'shown above'})});
    await expect(repeat).toHaveCount(1);
    await repeat.focus();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('treeitem', {name: 'Claude Code on ana-mbp, Dec 21, 09:58'}).first()).toBeFocused();
    await expect(page.locator('.trace > footer .beyond')).toHaveText('1 more record lies more than 3 links away.');
    await page.getByRole('button', {name: 'Follow 5 links'}).click();
    await expect(page).toHaveURL(/hops=5/);
    await expect(page.getByRole('treeitem', {name: 'Refunds redesign, version 4'})).toBeVisible();
    await expectAccessible(page);
  });

  test('opens a record’s details and traces from it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/history?from=commit:c3d4e5f');
    await page.getByRole('treeitem', {name: 'Refunds API'}).first().focus();
    await page.keyboard.press('Enter');
    const sheet = page.getByRole('dialog', {name: 'Work item Refunds API'});
    await expect(sheet).toBeVisible();
    await expect(sheet.getByRole('button', {name: 'Copy the command item:T-ihu5cyodam75'})).toBeVisible();
    await sheet.getByRole('link', {name: 'Trace from here'}).click();
    await expect(page).toHaveURL(/from=item(%3A|:)T-ihu5cyodam75/);
    await expect(page.locator('.answer')).toHaveText(/^Work item Refunds API/);
  });

  test('asks an auditor for a reason before opening another member’s older session (AC-188)', async ({page, world}) => {
    await world('full', 'ida');
    await signIn(page, '/history?from=commit:a1b2c3d');
    const form = page.getByRole('form', {name: 'Why do you open Ana Ruiz’s older session?'});
    await expect(form.getByLabel('Reason')).toBeVisible();
    await form.getByRole('button', {name: 'Open the session'}).click();
    await expect(form.getByRole('alert')).toHaveText('Write at least 10 characters, so the journal says why.');
    await form.getByLabel('Reason').fill('Audit of the refunds release, Dec 18');
    await form.getByRole('button', {name: 'Open the session'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Opened.'})).toHaveText('Opened. Your read of Ana Ruiz’s session is in Acme’s journal, with your reason.');
    await expect(page.locator('.restricted-body')).toContainText('Opened: Claude Code on ana-mbp.');
  });

  test('tells a team lead who is neither admin nor auditor that older sessions are for them (AC-188, D575)', async ({page, world}) => {
    await world('full', 'cara');
    await signIn(page, '/history?from=commit:a1b2c3d');
    await expect(page.locator('.restricted-body')).toHaveText('Ana Ruiz’s sessions older than 24 hours are visible to admins and auditors only.');
  });

  test('says when a start has no record or belongs to a project the reader cannot see', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/history?from=commit:c3d4e5x');
    await expect(page.locator('.answer')).toHaveText('No record matches “c3d4e5x”');
    await expect(page.getByRole('heading', {name: 'Nothing has that id'})).toBeVisible();
    await page.goto('/history?from=commit:0ff1ce5');
    await expect(page.locator('.answer')).toHaveText('You can trace only projects you can see. 0ff1ce5 belongs to a project you cannot see.');
  });
});
