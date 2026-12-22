import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

const LAUNCH = '/plans/P-ii8w0plan01';

test.describe('Plans and their text', () => {
  test.skip(realServer, 'The plan flows run on the fixture world until the server seeds the same moment.');

  test('lists the plans of EU fee launch with who does what, and opens one on it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/p/acme/eu-fee-launch/plans');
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
    await signIn(page, '/p/acme/payments/plans');
    await expect(page.locator('.page-head .context')).toHaveText('4 plans in Payments; Refunds redesign is a draft again');
    await page.getByRole('link', {name: 'Refunds redesign'}).click();
    await expect(page.getByRole('heading', {level: 1, name: 'Refunds redesign'})).toBeVisible();
    await expect(page.locator('.approval')).toHaveText('Approved at version 4 by Lea Park. Version 5 changed the body, so it is a draft again.');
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
    await expect(page).toHaveTitle('Refunds redesign · baton');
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

  test('traces a requirement from the plan body', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/plans/P-ii8hmdz02jjq');
    await page.getByRole('link', {name: 'Trace R4.3'}).click();
    await expect(page).toHaveURL(/\/trace\?from=plan(%3A|:)P-ii8hmdz02jjq%23R4\.3/);
  });
});

test.describe('Who does what', () => {
  test.skip(realServer, 'The plan flows run on the fixture world until the server seeds the same moment.');

  test('shows Lea who does what, with steps under their item and people by name, and she accepts Ana’s request', async ({page, world, consoleErrors}) => {
    void consoleErrors;
    await world('full', 'lea');
    await signIn(page, LAUNCH);
    await expect(page.locator('.page-head .context')).toHaveText('Lea Park owns it, approved at version 4, for Pricing proposal due Jan 15');
    await expect(page.getByRole('link', {name: /Who does what/})).toHaveAttribute('aria-current', 'page');
    const units = page.locator('.units .row-item');
    await expect(units.filter({hasText: 'Draft the summary'})).toHaveClass(/step/);
    await expect(units.filter({hasText: 'Draft the summary'}).locator('.n')).toHaveText('7');
    await expect(page.locator('.people-load .row-item')).toContainText(['Ana Ruiz', 'Ben Okafor', 'Cara Lind', 'Lea Park', 'Raj Mehta']);
    await expect(page.locator('.people-load .row-item').last()).toContainText('Away until Jan 6');
    await expectAccessible(page);
    const card = page.getByRole('region', {name: 'Ana asks to take Source review for FR fees'});
    await expect(card).toContainText('Ana has 4 of 5 open');
    await card.getByRole('button', {name: 'Accept'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Accepted.'})).toContainText('Ana Ruiz is responsible for Source review for FR fees');
    await expect(units.filter({hasText: 'Source review for FR fees'}).locator('[data-label="Responsible"]')).toContainText('Ana Ruiz');
  });

  test('Lea assigns nobody’s step from the picker at once, and reassigns someone’s work with a reason', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, LAUNCH);
    const step = page.locator('.units .row-item').filter({hasText: 'Draft the summary'});
    await step.getByRole('button', {name: /^Assign…/}).click();
    const picker = page.getByRole('dialog', {name: 'Who does it'});
    await expect(picker.getByRole('button', {name: /Lea Park/}).first()).toBeVisible();
    await picker.getByRole('searchbox').fill('writing');
    await picker.getByRole('button', {name: /^Ana Ruiz Research/}).click();
    await expect(page.getByRole('status').filter({hasText: 'Assigned to Ana Ruiz.'})).toBeVisible();
    await expect(step.locator('[data-label="Responsible"]')).toContainText('Ana Ruiz');

    const tests = page.locator('.units .row-item').filter({hasText: 'Fee cap tests for DE and NL'});
    await tests.getByRole('button', {name: 'More for Fee cap tests for DE and NL'}).click();
    await page.getByRole('group', {name: 'More for Fee cap tests for DE and NL'}).getByRole('button', {name: 'Reassign…'}).click();
    const sheet = page.getByRole('dialog', {name: 'Fee cap tests for DE and NL'});
    await sheet.getByRole('button', {name: /^Change…\s?, who does Fee cap tests/}).click();
    await page.getByRole('dialog', {name: 'Who does it'}).getByRole('button', {name: /^Cara Lind Software/}).click();
    const ask = page.getByRole('dialog', {name: 'Give Fee cap tests for DE and NL to Cara Lind?'});
    await expect(ask).toContainText('Raj Mehta is told, with your reason, when back on Jan 6.');
    await ask.getByLabel('Why, shown to Raj and Cara').fill('Raj is away until Jan 6; Cara has the caps open.');
    await ask.getByRole('button', {name: 'Give it to Cara'}).click();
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
    await expect(page.getByRole('region', {name: /^You asked to take step 3, Review the caps/})).toContainText('Lea Park decides, as the plan’s owner');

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
    await expect(dialog.getByRole('alert')).toContainText('Draft the summary: Nobody → Ana Ruiz. The preview below is new; check it and apply again.');
    await expect(dialog).toBeVisible();
    await expect(preview.locator('.row-item').filter({hasText: 'Draft the summary'})).toHaveCount(0);
    await dialog.getByRole('button', {name: 'Apply to 2 units'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Applied to 2 units.'})).toContainText('each get one inbox entry with your reason');
    await expect(dialog).toBeHidden();
  });
});
