import type {Locator} from '@playwright/test';
import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

const LAUNCH = '/plans/P-ii8w0plan01';

/**
 * The page scrolled to the anchor: it starts just below the sticky top bar, where the reader sees it whole, or as
 * near to it as the page can scroll when the anchor is close to the page's end.
 */
async function expectLandedOn(anchor: Locator): Promise<void> {
  await expect(anchor).toBeAttached();
  const where = () =>
    anchor.evaluate((element) => {
      const bar = document.querySelector('header.top')!.getBoundingClientRect().bottom;
      const top = element.getBoundingClientRect().top;
      const atTheEnd = window.scrollY >= document.documentElement.scrollHeight - window.innerHeight - 1;
      if (top < bar - 1) return `under the top bar, at ${top} px above its edge at ${bar} px`;
      return top <= bar + 48 || (atTheEnd && top < window.innerHeight) ? 'landed' : `not scrolled to: at ${top} px, the page at ${window.scrollY} px`;
    });
  await expect.poll(where).toBe('landed');
}

test.describe('Plans and their text', () => {
  test.skip(realServer, 'The plan flows run on the fixture world until the server seeds the same moment.');

  test('lists the plans of EU fee launch with who does what, and opens one on it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work/plans');
    await expect(page.locator('.page-head .context')).toHaveText('3 plans in EU fee launch; 1 has work with nobody on it');
    const plans = page.getByRole('region', {name: 'Plans in EU fee launch'}).or(page.locator('section.plans'));
    await expect(plans.locator('.row-item').first()).toContainText('4 of 14 with nobody');
    await expect(plans.locator('.row-item').nth(2)).toContainText('A document holds no work');
    await expectAccessible(page);
    await page.getByRole('link', {name: 'EU fee launch plan'}).click();
    await expect(page).toHaveURL(new RegExp(`${LAUNCH}$`));
    await expect(page.getByRole('heading', {level: 1, name: 'EU fee launch plan'})).toBeVisible();
  });

  test('reads a plan with its outline, its approval in words and its revisions', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/payments/work/plans');
    await expect(page.locator('.page-head .context')).toHaveText('4 plans in Payments; Refunds redesign is a draft again');
    await page.getByRole('link', {name: 'Refunds redesign'}).click();
    await expect(page.getByRole('heading', {level: 1, name: 'Refunds redesign'})).toBeVisible();
    await expect(page.locator('.approval')).toHaveText('A draft again: version 5 changed the text approved at version 4, so it needs a new approval.');
    const outline = page.getByRole('navigation', {name: 'Outline'});
    if (isMobile) {
      // On a phone the outline starts closed, so the plan's text comes first.
      await expect(outline.getByRole('link').first()).toBeHidden();
      await outline.getByText(/^Outline, \d+ sections$/).click();
    }
    await expect(outline.getByRole('link')).toContainText(['Refunds redesign', 'Summary', 'Requirements']);
    await expect(page.getByRole('region', {name: 'Currencies table'})).toBeVisible();
    // The plan never makes the page scroll sideways: only tables and code blocks scroll, inside their own box.
    const wider = await page.evaluate(() =>
      [...document.querySelectorAll('main *')]
        .filter((element) => element.getBoundingClientRect().right > document.documentElement.clientWidth + 1 && !element.closest('.wide'))
        .map((element) => `${element.tagName.toLowerCase()}.${element.className}`),
    );
    expect(wider).toEqual([]);
    await expectAccessible(page);
  });

  test('shows an older version read only, then comes back to the current one', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/plans/P-ii8hmdz02jjq');
    await expect(page).toHaveTitle('Refunds redesign · Payments · baton');
    await page.getByRole('link', {name: 'Show version 4'}).click();
    await expect(page).toHaveURL(/version=4/);
    await expect(page.getByText('You are reading version 4, read only.')).toBeVisible();
    await expect(page.locator('.reader')).not.toContainText('R4.5');
    await page.getByRole('link', {name: 'Read version 5'}).click();
    await expect(page.locator('.reader')).toContainText('R4.5 Partial refunds are allowed');
  });

  test('warns when a body changed outside a revision', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/plans/P-ii8hy6i0cnzb');
    await expect(page.getByText('The body devkit sent does not match version 2’s hash.')).toBeVisible();
  });

  test('opens a requirement that is a row of a requirements table at its row, with its Trace link (AC-103)', async ({page, world, isMobile, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/plans/P-ii8w0plan01/text');
    const row = page.locator('tr#R2\\.1');
    await expect(row).toBeAttached();
    await expect(row).not.toBeInViewport();
    const outline = page.getByRole('navigation', {name: 'Outline'});
    if (isMobile) await outline.getByText(/^Outline, \d+ sections$/).click();
    await outline.getByRole('link', {name: 'R2.1', exact: true}).click();
    await expect(page).toHaveURL(/\/plans\/P-ii8w0plan01\/text#R2\.1$/);
    await expect(row).toBeInViewport();
    await expect(row.getByRole('link', {name: 'Trace R2.1'})).toHaveAttribute('href', /from=plan(%3A|:)P-ii8w0plan01%23R2\.1/);
    expect(consoleErrors).toEqual([]);
  });

  test('lands on the requirement a link names, from a fresh load and from a work item’s criterion, below the top bar (AC-103)', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/inbox');
    // A fresh load of a link to a row of the launch plan's requirements table: the plan's text loads after the navigation.
    await page.goto('/plans/P-ii8w0plan01/text#R2.1');
    await expectLandedOn(page.locator('tr#R2\\.1'));
    // Refunds API's criterion links to R4.3 of the Refunds spec: the link opens the plan's text, where R4.3 is.
    await page.goto('/items/T-ihu5cyodam75');
    await page.getByRole('link', {name: 'P-ii8hmdz02jjq#R4.3'}).click();
    await expect(page).toHaveURL(/\/plans\/P-ii8hmdz02jjq\/text#R4\.3$/);
    await expectLandedOn(page.locator('li#R4\\.3'));
    expect(consoleErrors).toEqual([]);
  });

  test('wraps a long table cell between its words instead of cutting it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/plans/P-ii8hmdz02jjq');
    const cell = page.getByRole('region', {name: 'Currencies table'}).getByText('half up, in the original currency, never converted for display');
    await expect(cell).toBeVisible();
    const fits = await cell.evaluate((element) => element.scrollWidth <= element.clientWidth + 1);
    expect(fits, 'the cell shows all its words').toBe(true);
  });

  test('traces a requirement from the plan body', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/plans/P-ii8hmdz02jjq');
    await page.getByRole('link', {name: 'Trace R4.3'}).click();
    // The requirement traces in its project's History (the trace route left with the module restructure).
    await expect(page).toHaveURL(/\/projects\/acme\/payments\/history\?from=plan(%3A|:)P-ii8hmdz02jjq%23R4\.3/);
  });
});

test.describe('Who does what', () => {
  test.skip(realServer, 'The plan flows run on the fixture world until the server seeds the same moment.');

  test('shows Lea who does what, with steps under their item and people by name, and Ana’s request on its row, answered in the Inbox', async ({page, world, consoleErrors}) => {
    void consoleErrors;
    await world('full', 'lea');
    await signIn(page, LAUNCH);
    await expect(page.locator('.page-head .context')).toHaveText('Lea Park owns it, approved at version 4, for Pricing proposal due Jan 15');
    await expect(page.getByRole('link', {name: /Who does what/})).toHaveAttribute('aria-current', 'page');
    const units = page.locator('.units .row-item');
    await expect(units.filter({hasText: 'Write the report'})).toHaveClass(/step/);
    await expect(units.filter({hasText: 'Write the report'}).locator('.n')).toHaveText('7');
    await expect(page.locator('.people-load .row-item')).toContainText(['Ana Ruiz', 'Ben Okafor', 'Cara Lind', 'Lea Park', 'Raj Mehta']);
    await expect(page.locator('.people-load .row-item').last()).toContainText('Away until Jan 6');
    await expectAccessible(page);
    // A plan's take requests are answered in the Inbox, the only list of what waits (D250).
    await expect(page.getByRole('region', {name: 'Ana asks to take Source review for FR fees'})).toHaveCount(0);
    const asked = units.filter({hasText: 'Source review for FR fees'}).locator('[data-label="Responsible"]');
    await expect(asked).toContainText('Ana asks to take');
    await asked.getByRole('link', {name: /^Answer in your inbox/}).click();
    await expect(page).toHaveURL(/\/inbox$/);
  });

  test('keeps Give to… on a long Responsible name’s line on a phone, the name whole', async ({page, world, isMobile}) => {
    test.skip(!isMobile, 'At 1440 px the name and Give to… share one line in a wide cell.');
    await world('full', 'lea');
    await signIn(page, LAUNCH);
    await expect(page.locator('.units .row-item').first()).toBeVisible();
    const holders = await page.locator('.units [data-label="Responsible"] .holder').evaluateAll((all) =>
      all
        .filter((holder) => holder.querySelector('.btn.icon') && holder.querySelector('.trunc'))
        .map((holder) => {
          const name = holder.querySelector('.trunc') as HTMLElement;
          const give = (holder.querySelector('.btn.icon') as HTMLElement).getBoundingClientRect();
          const box = name.getBoundingClientRect();
          return {name: name.textContent?.trim(), onItsLine: give.top < box.top + parseFloat(getComputedStyle(name).lineHeight), cut: name.scrollWidth > name.clientWidth + 1 || name.scrollHeight > name.clientHeight + 1};
        }),
    );
    // Ben Okafor · Claude Cowork is wider than the phone's cell: it wraps, and Give to… stays beside its first line.
    expect(holders.map((one) => one.name)).toContain('Ben Okafor · Claude Cowork');
    expect(holders.filter((one) => !one.onItsLine || one.cut)).toEqual([]);
  });

  test('ends Give to… at the Responsible cell’s edge on every row of a phone, centered under More', async ({page, world}) => {
    // A phone's width, in either project: at 1440 px Give to… follows the name in a wide cell.
    await page.setViewportSize({width: 390, height: 844});
    await world('full', 'lea');
    await signIn(page, LAUNCH);
    await expect(page.locator('.units .row-item').first()).toBeVisible();
    const rows = await page.locator('.units .row-item').evaluateAll((all) =>
      all
        .map((row) => ({give: row.querySelector('[data-label="Responsible"] .holder > .btn.icon'), more: row.querySelector('.cell.end .btn'), title: row.querySelector('.row-link')?.textContent?.trim()}))
        .filter((one) => one.give && one.more)
        .map((one) => {
          const give = one.give!.getBoundingClientRect();
          const more = one.more!.getBoundingClientRect();
          return {title: one.title, off: Math.round(Math.abs(give.left + give.width / 2 - (more.left + more.width / 2)) * 10) / 10, height: Math.round(give.height)};
        }),
    );
    expect(rows.length).toBeGreaterThan(3);
    // One column for Give to…, the same on a one-line name and a wrapped one; its box stays 24 px high (D590).
    expect(rows.filter((one) => one.off >= 1 || one.height !== 24)).toEqual([]);
  });

  test('shows each Responsible person and agent whole, with Give to… beside them', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, LAUNCH);
    await expect(page.locator('.units .row-item').first()).toBeVisible();
    // Ben Okafor · Claude Cowork and Lea Park · Claude Cowork fit their cell, as the Work list shows them.
    const cut = await page.locator('.units [data-label="Responsible"] .holder .trunc').evaluateAll((names) =>
      names.filter((name) => name.scrollWidth > name.clientWidth).map((name) => name.textContent?.trim()),
    );
    expect(cut).toEqual([]);
  });

  test('Lea gives nobody’s step and someone’s work to another with the board’s Give to…', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, LAUNCH);
    const step = page.locator('.units .row-item').filter({hasText: 'Write the report'});
    // One way to give work, the board's (D249): Give to… on the row, whoever holds it.
    await step.getByRole('button', {name: 'Give Write the report to…'}).click();
    const giveStep = page.getByRole('dialog', {name: 'Give Write the report to…'});
    await giveStep.getByRole('radio', {name: /^Ana Ruiz,/}).check();
    await giveStep.getByRole('button', {name: 'Give it to Ana'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Given to Ana Ruiz.'})).toBeVisible();
    await expect(step.locator('[data-label="Responsible"]')).toContainText('Ana Ruiz');

    const tests = page.locator('.units .row-item').filter({hasText: 'Fee cap tests for DE and NL'});
    await tests.getByRole('button', {name: 'More for Fee cap tests for DE and NL'}).click();
    // A plan's Reassign… is Give to…, the board's dialog (D249).
    await page.getByRole('group', {name: 'More for Fee cap tests for DE and NL'}).getByRole('button', {name: 'Give to…'}).click();
    const give = page.getByRole('dialog', {name: 'Give Fee cap tests for DE and NL to…'});
    await give.getByRole('radio', {name: /^Cara Lind,/}).check();
    await expect(give.locator('.consequences li').first()).toHaveText('Raj Mehta is away until Jan 6 and sees your reason when back.');
    await give.getByLabel('Why, shown to Raj and Cara').fill('Raj is away until Jan 6; Cara has the caps open.');
    await give.getByRole('button', {name: 'Give it to Cara'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Given to Cara Lind.'})).toBeVisible();
    await expect(tests.locator('[data-label="Responsible"]')).toContainText('Cara Lind');
  });

  test('Ben asks to take nobody’s work, takes the team’s, and hands back his own with a reason', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, LAUNCH);
    await expect(page.locator('.page-head .context')).toHaveText('Lea Park owns it and decides who does what');
    await expect(page.getByRole('button', {name: 'Distribute…'})).toHaveCount(0);
    const units = page.locator('.units .row-item');
    await units.filter({hasText: 'Review the caps'}).getByRole('button', {name: /^Ask to take it/}).click();
    await expect(page.getByRole('status').filter({hasText: 'Asked.'})).toContainText('Lea Park decides');
    await expect(units.filter({hasText: 'Review the caps'})).toContainText('You asked');
    // What the reader sent waits in the Inbox's Sent by you, not on the plan (D250).
    await expect(page.getByRole('region', {name: /^You asked to take step 3, Review the caps/})).toHaveCount(0);

    await units.filter({hasText: '4 Recommendation'}).getByRole('button', {name: /^Take it/}).click();
    await expect(page.getByRole('status').filter({hasText: 'Taken.'})).toContainText('4 Recommendation is yours');
    await expect(units.filter({hasText: '4 Recommendation'}).locator('[data-label="Responsible"]')).toContainText('Ben Okafor');

    await units.filter({hasText: 'Fee elasticity by segment'}).getByRole('button', {name: /^Hand back…/}).click();
    const dialog = page.getByRole('dialog', {name: 'Hand back Fee elasticity by segment?'});
    await expect(dialog).toContainText('It goes back to nobody, and anyone in EU fee launch can ask to take it.');
    await dialog.getByLabel('Why, shown to Lea').fill('Out of scope for the Jan 15 proposal.');
    await dialog.getByRole('button', {name: 'Hand it back'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Handed back.'})).toBeVisible();
    await expect(units.filter({hasText: 'Fee elasticity by segment'}).locator('[data-label="Responsible"]')).toContainText('Nobody');
  });

  test('Lea distributes the open work: the preview, a stale refusal with a fresh preview, then apply', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, LAUNCH);
    await page.getByRole('button', {name: 'Distribute…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Distribute the open work of EU fee launch plan?'});
    const preview = dialog.getByRole('group', {name: 'The result'});
    await expect(preview.locator('.row-item').filter({hasText: 'Source review for FR fees'})).toContainText('has research; free capacity 1');
    await expect(preview.locator('.row-item').filter({hasText: 'Fee caps for ES'})).toContainText('No one with code has free capacity: Raj Mehta is away until Jan 6.');
    await expect(dialog.getByRole('button', {name: 'Apply to 3 units'})).toBeVisible();
    await expectAccessible(page);

    // Someone gives step 7 to Ana while Lea reads the preview.
    const changed = await page.request.post('/v1/runs/run_01jfb0q4z6x8n2m4k6h8g0f2b1/steps/stp_01jfb0q4z6x8n2m4k6h8g0s007:assign', {
      headers: {'X-Baton-CSRF': 'csrf-fixture', 'Idempotency-Key': 'e2e-stale-1'},
      data: {responsible: {member: 'mbr_ana'}},
    });
    expect(changed.ok()).toBe(true);

    await dialog.getByLabel(/^Why, shown to the 2 people it changes/).fill('Ana is out until Thursday; spreading her steps.');
    await dialog.getByRole('button', {name: 'Apply to 3 units'}).click();
    await expect(dialog.getByRole('alert')).toContainText('Something changed since this preview, so nothing was applied');
    await expect(dialog.getByRole('alert')).toContainText('Write the report: Nobody → Ana Ruiz. The preview below is new; check it and apply again.');
    await expect(dialog).toBeVisible();
    await expect(preview.locator('.row-item').filter({hasText: 'Write the report'})).toHaveCount(0);
    await dialog.getByRole('button', {name: 'Apply to 2 units'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Applied to 2 units.'})).toContainText('each get one inbox entry with your reason');
    await expect(dialog).toBeHidden();
  });
});
