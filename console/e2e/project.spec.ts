import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

const BASE = '/projects/acme/eu-fee-launch';

test.describe('Project pages', () => {
  test.skip(realServer, 'The project flows run on the fixture world until the server seeds the same moment.');

  test('the overview is the project’s front page: who owns it and three answers that lead into Work and Live', async ({page, world, consoleErrors}) => {
    void consoleErrors;
    await world('full', 'lea');
    await signIn(page, BASE);
    await expect(page.getByRole('heading', {level: 1, name: 'EU fee launch'})).toBeVisible();
    await expect(page).toHaveTitle('Overview · EU fee launch · baton');
    await expect(page.locator('.page-head .trail')).toHaveText('Project overview');
    // The state chip and the sentence are items of one flex line: read as rendered, each apart.
    await expect(page.locator('.page-head .idline')).toHaveText('Active Owned by the Payments team · Maintained by Lea Park · Due dates in Madrid time', {useInnerText: true});
    await expect(page.getByRole('navigation', {name: 'Project'})).toHaveCount(0);
    await expect(page.getByRole('region', {name: 'Where it stands'})).toContainText('2 of 10 done');
    await expect(page.getByRole('region', {name: 'Right now'})).toContainText('5 people and 7 agents');
    await expect(page.getByRole('region', {name: 'In the way'})).toContainText('In progress holds 4, over its limit of 3.');
    await expect(page.getByRole('link', {name: 'Open Live'})).toHaveAttribute('href', '/projects/acme/eu-fee-launch/live');
    await expect(page.locator('.who-list')).toHaveCount(0);
    await expect(page.locator('main')).not.toContainText(/branch/i);
    await expect(page.locator('.page-head .btn.primary')).toHaveCount(0);
    await expectAccessible(page);
  });

  test('says whole who wrote the handoff note and when, on a phone too', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, BASE);
    const meta = page.getByRole('region', {name: 'Handoff note'}).locator('header .meta');
    await expect(meta).toContainText('What the next person needs to know;');
    expect(await meta.evaluate((line) => line.scrollWidth > line.clientWidth)).toBe(false);
  });

  test('a maintainer adds a milestone and is asked why before closing one with open items', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `${BASE}/work/milestones`);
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
    await signIn(page, `${BASE}/settings/members`);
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

  test('says on the card and in In the way that an item is due after its milestone (R58.6, AC-513)', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, BASE);
    await expect(page.getByRole('region', {name: 'In the way'})).toContainText('Volume check for NL is due Jan 19, after its milestone Pricing proposal (Jan 15).');
    await signIn(page, `${BASE}/work`);
    const card = page.locator('article.wcard').filter({hasText: 'Volume check for NL'});
    await expect(card.locator('.due')).toHaveText('Due Jan 19, after its milestone');
    await expect(card.locator('.due')).toHaveClass(/warn-text/);
  });

  test('sources say what each is and what in it is claimed now, and how to add one', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `${BASE}/settings/sources`);
    const rows = page.locator('.sources-list .row-item');
    await expect(rows.filter({hasText: 'Pricing'}).first()).toContainText('3 sections of EU fee report.docx');
    await expect(rows.filter({hasText: 'EU fee benchmarks'})).toContainText('Research corpus, version 3');
    await expect(rows.filter({hasText: 'acme/fee-engine'})).toContainText('GitHub repository');
    await page.getByRole('button', {name: 'Add a source'}).click();
    const sheet = page.getByRole('dialog', {name: 'Add a source'});
    await sheet.getByText('A dataset').click();
    await expect(sheet.locator('bt-command code')).toHaveText('baton source bind bigquery://acme-analytics/sales --kind dataset --project acme/eu-fee-launch');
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
    // Lea's launch checklist, held from a terminal outside any agent, is hers like the others (D726).
    // The parts of one document under it, once (console.md, Several claims in one sentence).
    await expect(dialog).toContainText('Lea Park’s claims on 2 Market size and 3 Fees by country in EU fee report.docx, and Launch checklist.docx');
    await expect(dialog).toContainText('The lock on EU fee benchmarks');
    await expect(dialog.getByRole('link', {name: 'Open Live'})).toBeVisible();
  });

  test('keeps keyboard focus on Save changes when the save fails, so Lea can try again from where she is', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, `${BASE}/settings`);
    // Someone changed the board limits since the page read them: baton refuses the save.
    await page.route('**/v1/board/limits*', (route) =>
      route.request().method() === 'PUT'
        ? route.fulfill({status: 412, contentType: 'application/problem+json', body: JSON.stringify({type: 'https://baton.firefly.dev/problems/stale-version', title: 'stale version', status: 412})})
        : route.fallback(),
    );
    await page.getByRole('group', {name: 'Work board limits'}).getByLabel('In progress').fill('4');
    const bar = page.getByRole('region', {name: 'Unsaved changes'});
    const save = bar.getByRole('button', {name: 'Save changes'});
    await save.focus();
    await page.keyboard.press('Enter');
    await expect(bar.locator('.error')).toBeVisible();
    await expect(save).toBeFocused();
    await expect(save).toBeEnabled();
  });

  test('a contributor reads the settings without changing them', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, `${BASE}/settings`);
    await expect(page.locator('.page-head .context')).toContainText('change');
    await expect(page.locator('form.settings').getByLabel('Name', {exact: true})).toBeDisabled();
    await expect(page.getByRole('button', {name: /^Archive/})).toHaveCount(0);
  });
});
