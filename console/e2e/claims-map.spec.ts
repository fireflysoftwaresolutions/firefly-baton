import {createRequire} from 'node:module';
import type {Page} from '@playwright/test';
import {expect, realServer, settled, signIn, test} from './support.ts';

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

interface Control {
  role: string;
  name: string;
}

const named = (pattern: RegExp) => (control: Control) => pattern.test(control.name);

/** The focused control's role and name, after checking it has a name and shows its focus: an outline or a shadow on
 * it, its row or its node. */
async function focusedControl(page: Page): Promise<Control> {
  const focused = page.locator(':focus');
  // The snapshot quotes the whole line when the name holds ": ", as a sub-agent's line on Live does.
  const [, role = '', name = ''] = /^- '?([\w-]+) "((?:[^"\\]|\\.)*)"/.exec(await focused.ariaSnapshot()) ?? [];
  expect(name, `the control the focus reached (${role}) has a name`).not.toBe('');
  const shown = await focused.evaluate((element) => {
    const shows = (el: Element) => {
      const style = getComputedStyle(el);
      return (style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) > 0) || style.boxShadow !== 'none';
    };
    // A row link shows it on its row, a tree item on its node (system.css).
    const marks = [element, element.closest('.row-item'), element.querySelector(':scope > .node')];
    return marks.some((mark) => mark !== null && shows(mark));
  });
  expect(shown, `${role} "${name}" shows its focus`).toBe(true);
  return {role, name};
}

/** Presses ``key`` until the focused control is the one ``wanted`` picks, at most 150 times, checking every control
 * the focus reaches on the way; a press that takes the focus out of the page to the browser moves on. */
async function moveTo(page: Page, key: string, wanted: (control: Control) => boolean): Promise<string> {
  for (let presses = 0; presses < 150; presses++) {
    await page.keyboard.press(key);
    if (!(await page.evaluate(() => document.hasFocus() && document.activeElement !== document.body))) continue;
    const control = await focusedControl(page);
    if (wanted(control)) return control.name;
  }
  throw new Error(`${key} never reached the control`);
}

test.describe('Live, In use', () => {
  test.skip(realServer, 'The In use flows run on the fixture world until the server seeds the same moment.');

  // AC-465: who holds which part and who waits, one card per source; the line whole above the fold, on two lines on a phone
  test('answers who holds which part and who waits for it, one card per source', async ({page, world, isMobile, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live/in-use');
    await expect(page.getByRole('heading', {level: 1, name: 'Live'})).toBeVisible();
    await expect(page.getByRole('navigation', {name: 'Views of now'}).getByRole('link', {name: /^In use/})).toHaveAttribute('aria-current', 'page');
    // What needs the lead comes first (D695, D928): Cara's session stopped sending heartbeats, so her claim is named
    // by her and its time before the wait, with no path and no count, before the lead scrolls to acme/fee-engine.
    const answer = page.locator('.answer');
    await expect(answer).toHaveText('Cara’s claim lapses at 10:43, and 1 more lapses; Ben waits for 3 Fees by country');
    // Whole and above the fold: one line at 1440 px, two on a phone, the head's clamp cutting nothing.
    const fit = await answer.evaluate((line) => ({
      cut: line.scrollHeight > line.clientHeight + 1,
      lines: Math.round(line.getBoundingClientRect().height / parseFloat(getComputedStyle(line).lineHeight)),
      bottom: line.getBoundingClientRect().bottom,
    }));
    expect(fit.cut).toBe(false);
    expect(fit.lines).toBe(isMobile ? 2 : 1);
    expect(fit.bottom).toBeLessThanOrEqual(page.viewportSize()!.height);
    const cards = page.locator('section.card.src');
    await expect(cards.locator('h2')).toHaveText(['Pricing', 'EU fee benchmarks', 'acme-analytics', 'Pricing share', 'acme/fee-engine']);
    await expect(cards.first().locator('.meta')).toHaveText('SharePoint library; edits in other apps are not stopped');
    const pricing = page.getByRole('tree', {name: 'Pricing'});
    // Flat rows, file › part; screen readers hear the part, then its file.
    const fees = pricing.getByRole('treeitem', {name: 'EU fee report.docx › 3 Fees by country, section'});
    await expect(fees.locator('.name > .trunc')).toHaveText('EU fee report.docx › 3 Fees by country');
    await expect(fees).not.toHaveAttribute('aria-expanded', /.*/);
    await expect(fees.locator('.pill')).toHaveText(['Lea Park', 'Ben waits']);
    await expect(fees).toHaveAccessibleDescription(/^section of EU fee report\.docx: exclusive, advisory, Lea Park, until 11:41; Ben Okafor waits, 1st/);
    await expect(page.getByRole('tree', {name: 'EU fee benchmarks'}).getByRole('treeitem', {name: 'Topic: interchange-caps'}).locator('.pill')).toHaveText('Ana Ruiz, intent');
    await expect(page.getByRole('tree', {name: 'Pricing share'}).getByRole('treeitem', {name: 'drafts/'})).toBeVisible();
    // The stale holder's claim says when it lapses; nothing on the map names a branch.
    await expect(page.getByRole('tree', {name: 'acme/fee-engine'}).getByRole('treeitem', {name: 'caps/'}).locator('.away-tag')).toHaveText('lapses at 10:43');
    await expect(page.locator('main')).not.toContainText('feat/eu-fee-caps');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('opens a part’s claim in the sheet by keyboard, and F6 moves between the trees and the sheet', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live/in-use');
    const market = page.getByRole('treeitem', {name: 'EU fee report.docx › 2 Market size, section'});
    await market.focus();
    await page.keyboard.press('ArrowDown');
    const fees = page.getByRole('treeitem', {name: 'EU fee report.docx › 3 Fees by country, section'});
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

  // AC-75: by keyboard alone Lea finds Ana's claim in In use and breaks it with a reason: every control she reaches has a
  // name and a visible focus, the confirmation is announced, and axe finds nothing on People, In use and the dialog
  test('breaks a claim by keyboard alone, each control named with a visible focus, and People, In use and the dialog pass axe', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'A keyboard walk of the desktop layout.');
    await world('full', 'lea');
    await signIn(page, '/projects/acme/payments/live');
    await expect(page.getByRole('region', {name: 'People'})).toBeVisible();
    await settled(page);
    await expectAccessible(page);
    // Once round every control of People, then on to In use.
    expect(await moveTo(page, 'Tab', named(/^Skip to content$/))).toBe('Skip to content');
    expect(await moveTo(page, 'Tab', named(/^Skip to content$/))).toBe('Skip to content');
    expect(await moveTo(page, 'Tab', named(/^In use/))).toMatch(/^In use/);
    await page.keyboard.press('Enter');
    await expect(page.getByRole('tree', {name: 'acme/payments'})).toBeVisible();
    await settled(page);
    await expectAccessible(page);
    expect(await moveTo(page, 'Tab', named(/^Skip to content$/))).toBe('Skip to content');
    expect(await moveTo(page, 'Tab', named(/^Skip to content$/))).toBe('Skip to content');
    await moveTo(page, 'Tab', (control) => control.role === 'treeitem');
    expect(await moveTo(page, 'ArrowDown', named(/^api\//))).toMatch(/^api\//);
    await page.keyboard.press('Enter');
    // The sheet takes the focus to its heading, so a screen reader hears which claim opened.
    await expect(page.getByRole('dialog', {name: 'src/api/**'}).getByRole('heading', {name: 'src/api/**'})).toBeFocused();
    expect(await moveTo(page, 'Tab', named(/^Break claim…$/))).toBe('Break claim…');
    await page.keyboard.press('Enter');
    // The dialog opens on its reason, the one thing it needs first.
    const dialog = page.getByRole('dialog', {name: 'Break Ana Ruiz’s claim on src/api/**?'});
    await expect(dialog.getByLabel(/^Reason/)).toBeFocused();
    expect((await focusedControl(page)).name).toMatch(/^Reason/);
    await settled(page);
    await expectAccessible(page);
    await page.keyboard.type('Ana is out today and Ben needs the refund handler.');
    expect(await moveTo(page, 'Tab', named(/^Break it even though/))).toMatch(/^Break it even though/);
    await page.keyboard.press('Space');
    expect(await moveTo(page, 'Tab', named(/^Break claim$/))).toBe('Break claim');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('status').filter({hasText: 'Claim broken.'})).toHaveText('Claim broken. Ben Okafor holds src/api/users.py now.');
  });

  test('opens and closes a claim lower on the map without moving the map', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live/in-use');
    // The last source's claim, scrolled to: the page is far from its top.
    const caps = page.getByRole('tree', {name: 'acme/fee-engine'}).getByRole('treeitem', {name: /^caps\//});
    await caps.scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(200);
    await caps.click();
    const sheet = page.locator('dialog.sheet');
    await expect(sheet).toBeVisible();
    await expect(page).toHaveURL(/claim=/);
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(200);
    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    await expect(page).not.toHaveURL(/claim=/);
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(200);
    await expect(caps).toBeInViewport();
  });

  test('breaks a claim, naming what the waiter asked for and what leaves the handoff', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/payments/live/in-use?node=src_payments:src/api&claim=clm_ana_api');
    await expect(page.locator('.answer')).toHaveText('Cara’s claim lapses at 10:43; Ben waits for src/api/users.py');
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

  test('lists in Needs attention the waits and the stale holders, and says so once nothing needs attention (AC-468)', async ({page, world, isMobile, consoleErrors}) => {
    await world('needs-attention', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live/in-use');
    const views = page.getByRole('navigation', {name: 'Show'});
    // The view switch counts the parts the view lists, as the tabs count theirs.
    const attention = views.getByRole('link', {name: 'Needs attention, 3 parts'});
    await expect(attention).toHaveText('Needs attention 3');
    await attention.click();
    await expect(page).toHaveURL(/show=attention/);
    await expect(page.locator('section.card.src h2')).toHaveText(['Pricing', 'acme/fee-engine']);
    // Ben waits for 3 Fees by country; Tom's Cowork and Cara's session stopped, so their claims lapse, the writer's
    // section listed before the code; Raj's live claim is not listed.
    const fees = page.getByRole('treeitem', {name: 'EU fee report.docx › 3 Fees by country, section'});
    await expect(fees.locator('.pill')).toHaveText(['Lea Park', 'Ben waits']);
    const reco = page.getByRole('treeitem', {name: 'EU fee report.docx › 4 Recommendation, section'});
    await expect(reco.locator('.away-tag')).toHaveText('lapses at 10:50');
    const engine = page.getByRole('tree', {name: 'acme/fee-engine'});
    const caps = engine.getByRole('treeitem', {name: 'caps/'});
    await expect(caps.locator('.away-tag')).toHaveText('lapses at 10:43');
    await expect(engine.getByRole('treeitem', {name: 'page.tsx'})).toHaveCount(0);
    await expect(engine.getByRole('treeitem', {name: 'pricing/'})).toHaveCount(0);
    await expectAccessible(page);
    // Lea frees all three: she releases the section Ben waits for, then breaks Tom's and Cara's stuck claims.
    await fees.click();
    const feesSheet = page.getByRole('dialog', {name: '3 Fees by country'});
    await feesSheet.getByRole('button', {name: 'Release'}).click();
    await expect(page.getByRole('status', {name: 'Notifications'})).toContainText('Ben Okafor holds');
    if (isMobile) await page.keyboard.press('Escape');
    await reco.click();
    const recoSheet = page.getByRole('dialog', {name: '4 Recommendation', exact: true});
    await expect(recoSheet.locator('bt-banner')).toContainText('Tom Nguyen’s Claude Cowork was last seen at 10:29. The claim lapses by itself at 10:50, in 8 min.');
    await recoSheet.getByRole('button', {name: 'Break claim…'}).click();
    const recoDialog = page.getByRole('dialog', {name: /^Break Tom Nguyen’s claim/});
    await recoDialog.getByLabel(/^Reason/).fill('Tom’s Cowork stopped and the recommendation is due today.');
    await recoDialog.getByRole('button', {name: 'Break claim'}).click();
    await expect(recoSheet).toContainText('it was broken');
    if (isMobile) await page.keyboard.press('Escape');
    await caps.click();
    const capsSheet = page.getByRole('dialog', {name: 'src/fees/caps/**', exact: true});
    await capsSheet.getByRole('button', {name: 'Break claim…'}).click();
    const dialog = page.getByRole('dialog', {name: /^Break Cara Lind’s claim/});
    await dialog.getByLabel(/^Reason/).fill('Cara’s session stopped and the caps are needed today.');
    await dialog.getByRole('button', {name: 'Break claim'}).click();
    await expect(page.getByRole('status', {name: 'Notifications'})).toContainText('Claim broken.');
    // The toast of Tom's break may still show: the sheet saying the claim ended is this break's own answer.
    await expect(capsSheet).toContainText('it was broken');
    if (isMobile) await page.keyboard.press('Escape');
    await expect(page.locator('.sources-map > .nothing')).toHaveText('Nothing needs attention: nobody waits, and every holder’s session is live. Show all parts');
    await expect(views.getByRole('link', {name: 'Needs attention', exact: true})).toHaveAttribute('aria-current', 'page');
    await page.getByRole('link', {name: 'Show all parts'}).click();
    await expect(page).not.toHaveURL(/show=/);
    await expect(views.getByRole('link', {name: 'All parts'})).toHaveAttribute('aria-current', 'page');
    expect(consoleErrors).toEqual([]);
  });

  test('finds a part by its name in either view, and Enter opens its claim', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live/in-use?show=attention');
    // Ben's table is live and nobody waits for it, so Needs attention finds nothing by its name; All parts does.
    await page.getByRole('searchbox', {name: 'Find a part'}).fill('orders');
    await expect(page.locator('.sources-map > .nothing')).toHaveText('No part that needs attention matches “orders”.');
    // The words found stay in the address, so they stay found in All parts.
    await expect(page).toHaveURL(/find=orders/);
    await page.getByRole('navigation', {name: 'Show'}).getByRole('link', {name: 'All parts'}).click();
    await expect(page.locator('section.card.src h2')).toHaveText(['acme-analytics']);
    await expectAccessible(page);
    await page.getByRole('searchbox', {name: 'Find a part'}).press('Enter');
    await expect(page).toHaveURL(/claim=clm_ben_orders_eu/);
    await expect(page.getByRole('dialog', {name: 'Dataset: sales.orders'})).toBeVisible();
  });

  test('shows the claims over a whole repository above its paths', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/ledger/live/in-use');
    const tree = page.getByRole('tree', {name: 'acme/ledger'});
    const whole = tree.getByRole('treeitem').first();
    await expect(whole.locator('.name .trunc')).toHaveText('All of acme/ledger');
    await expect(whole.locator('.pill')).toHaveText('Lea Park, intent');
    await expect(whole).toHaveAccessibleDescription(/^the whole source: intent, Lea Park/);
  });

  test('says what to do when the map cannot load, nothing is claimed, or the project is not visible', async ({page, world}) => {
    await world('error', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live/in-use');
    await expect(page.getByRole('alert')).toContainText('baton could not load what is in use');
    await expect(page.getByRole('alert')).toContainText('Claims still apply, and your agents keep working; only this view is missing.');
    await world('empty', 'lea');
    await page.getByRole('button', {name: 'Try again'}).click();
    await expect(page.locator('.answer')).toHaveText('Nothing is in use in EU fee launch right now');
    await expect(page.getByRole('heading', {name: 'How parts get here'})).toBeVisible();
    await world('denied', 'lea');
    await page.reload();
    await expect(page.locator('.answer')).toHaveText('EU fee launch is visible to its team only');
  });
});
