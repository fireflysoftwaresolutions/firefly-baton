import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

const LAUNCH_PLAN = '/plans/P-ii8w0plan01';

test.describe('My work', () => {
  test.skip(realServer, 'My work runs on the fixture world until the server seeds the same moment.');

  test('lists Lea’s items and the step given to her under their projects, counted as People on this plan counts her', async ({page, world, isMobile, consoleErrors}) => {
    void consoleErrors;
    await world('full', 'lea');
    await signIn(page, '/my-work');
    const context = page.locator('.page-head .context');
    await expect(context).toHaveText('4 open for you and Claude Cowork: 3 items and 1 step in 2 projects');

    const launch = page.getByRole('region', {name: 'EU fee launch'});
    const rows = launch.locator('.row-item');
    await expect(rows.locator('.row-link')).toHaveText(['2 Market size', '3 Fees by country', '8 Review and approve']);
    const step = rows.nth(2);
    await expect(step.locator('.caption')).toHaveText('Step of EU fee benchmarks');
    await expect(step.locator('bt-state-chip')).toContainText('Pending');
    await expect(step.locator('.under')).toHaveText('Waits for 7 Write the report');
    await expect(step.locator('.due-cell')).toHaveText(/Jan 9/);
    await expect(step.getByRole('link', {name: '8 Review and approve'})).toHaveAttribute('href', '/runs/run_01jfb0q4z6x8n2m4k6h8g0f2b1?step=8');
    await expect(rows.nth(1).locator('.who')).toContainText('Lea Park · Claude Cowork');
    const payments = page.getByRole('region', {name: 'Payments'});
    await expect(payments.locator('.row-item .caption')).toHaveText(['Task']);
    await expect(payments.locator('.row-item .due-cell')).toHaveText(['No date']);
    await expect(page.locator('.team-line')).toHaveText(/2 items given to the Payments team wait for one of you to take them\.\s*Open the Inbox/);
    if (isMobile) {
      // On a phone no cell is hidden: every row says its due line, and who only when an agent holds it.
      await expect(page.locator('.mine-list .row-item .due-cell')).toHaveText(['Due Jan 7', 'Due Jan 9', 'Due Jan 9', 'No date']);
      await expect(page.locator('.mine-list .row-item .who:visible .trunc')).toHaveText(['Lea Park · Claude Cowork']);
    }
    await expectAccessible(page);

    // The total is the first number of Lea's own row in People on this plan, read at the same moment (AC-414).
    const total = Number((await context.textContent())!.split(' ')[0]);
    await page.goto(LAUNCH_PLAN);
    const people = page.getByRole('region', {name: 'People on this plan'}).or(page.locator('section.people-load'));
    await expect(people.locator('.row-item').filter({hasText: 'Lea Park'}).locator('.capacity')).toHaveText(`Lea Park has ${total} of 5 open`);
  });

  test('a step given to Lea with Give to… arrives in her open My work, counted and announced', async ({page, world, context}) => {
    await world('full', 'lea');
    await signIn(page, '/my-work');
    await expect(page.locator('.page-head .context')).toHaveText('4 open for you and Claude Cowork: 3 items and 1 step in 2 projects');

    const plan = await context.newPage();
    await plan.goto(LAUNCH_PLAN);
    const unit = plan.locator('.units .row-item').filter({hasText: 'Write the report'});
    await unit.getByRole('button', {name: 'Give Write the report to…'}).click();
    const give = plan.getByRole('dialog', {name: 'Give Write the report to…'});
    await give.getByRole('radio', {name: /^Lea Park/}).first().check();
    await give.getByRole('button', {name: /^Give it to/}).click();
    await expect(plan.getByRole('status').filter({hasText: 'Given to'})).toBeVisible();
    await plan.close();

    await expect(page.locator('.page-head .context')).toHaveText('5 open for you and Claude Cowork: 3 items and 2 steps in 2 projects');
    const arrived = page.getByRole('region', {name: 'EU fee launch'}).locator('.row-item').filter({has: page.getByRole('link', {name: '7 Write the report'})});
    await expect(arrived.locator('.under')).toHaveText('Waits for 6 Fact check');
    // The shell's one polite region (bt-live-region) speaks the summary.
    await expect(page.locator('bt-live-region [aria-live="polite"]')).toHaveText('My work changed: 1 step added.');
  });

  test('Ben’s step held by his agent names him first, and his context line counts his two agents', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/my-work');
    await expect(page.locator('.page-head .context')).toHaveText(/^\d+ open for you and your 2 agents: \d+ items? and 1 step in /);
    const fact = page.locator('.mine-list .row-item').filter({hasText: 'Fact check'});
    await expect(fact.locator('.caption')).toHaveText('Step of EU fee benchmarks');
    await expect(fact.locator('bt-state-chip')).toContainText('Running');
    await expect(fact.locator('.who')).toContainText('Ben Okafor · Claude Cowork');
  });

  // AC-467: at 1440 px the head and every row line up in Work, State, Who does it and Due, and Who does it reads whole
  test('lines every row up under the four heads at 1440 px, and shows who does the work whole with nothing to hover', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'A phone stacks each row instead of four columns.');
    await world('full', 'ana');
    await signIn(page, '/my-work');
    const lists = page.locator('.mine-list');
    await expect(lists).toHaveCount(2);
    const lefts = (cells: Element[]) => cells.map((cell) => Math.round(cell.getBoundingClientRect().left));
    for (const list of await lists.all()) {
      const head = list.locator('.row-head > span');
      await expect(head).toHaveText(['Work', 'State', 'Who does it', 'Due']);
      const columns = await head.evaluateAll(lefts);
      for (const row of await list.locator('.row-item').all()) expect(await row.locator(':scope > .cell').evaluateAll(lefts)).toEqual(columns);
    }
    const who = page.locator('.mine-list .row-item').filter({hasText: 'EU fee benchmarks'}).locator('.who');
    await expect(who.locator('.trunc')).toHaveText('Ana Ruiz · Claude in claude.ai');
    expect(await who.locator('.trunc').evaluate((words) => words.scrollWidth <= words.clientWidth)).toBe(true);
    await expect(who.locator('[title], [popovertarget], [aria-describedby]')).toHaveCount(0);
  });

  test('Ana’s step of a run with no item names the run’s goal and has no date', async ({page, world}) => {
    await world('full', 'ana');
    await signIn(page, '/my-work');
    const rows = page.getByRole('region', {name: 'EU fee launch'}).locator('.row-item');
    const step = rows.last();
    await expect(step.locator('.row-link')).toHaveText('2 Compare row counts with v12');
    await expect(step.locator('.caption')).toHaveText('Step of the run Check the v13 extract of sales.orders');
    await expect(step.locator('.due-cell')).toHaveText('No date');
    await step.locator('.row-link').click();
    await expect(page).toHaveURL(/\/runs\/run_01jfb0q4z6x8n2m4k6h8g0f2d3\?step=2$/);
  });

  test('says how work gets here when nothing is on the reader', async ({page, world}) => {
    await world('empty', 'lea');
    await signIn(page, '/my-work');
    await expect(page.locator('.page-head .context')).toHaveText('Nothing is on you or your agents');
    await expect(page.getByRole('heading', {level: 2, name: 'How work gets here'})).toBeVisible();
    await expectAccessible(page);
  });

  test('holds one card of the real shape while the read is on its way, with nothing to focus or read in it', async ({page, world}) => {
    await world('full', 'lea');
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route('**/v1/assignments*', async (route) => {
      await held;
      await route.continue();
    });
    await signIn(page, '/my-work');
    await expect(page.locator('.page-head .context')).toHaveText('Loading your work…');
    const skeleton = page.locator('section.mine-list.skeleton');
    await expect(skeleton).toHaveAttribute('aria-busy', 'true');
    await expect(skeleton).toHaveAttribute('inert', '');
    await expect(skeleton.locator('.row-item')).toHaveCount(3);
    await expectAccessible(page);
    release();
    await expect(page.locator('.page-head .context')).toHaveText('4 open for you and Claude Cowork: 3 items and 1 step in 2 projects');
  });

  test('says what still works when the read fails, and tries again', async ({page, world}) => {
    await world('full', 'lea');
    await page.route('**/v1/assignments*', (route) => route.fulfill({status: 500, contentType: 'application/problem+json', body: JSON.stringify({type: 'unavailable', title: 'Unavailable', status: 500})}));
    await signIn(page, '/my-work');
    await expect(page.locator('.page-head .context')).toHaveText('Your work could not load');
    await expect(page.getByRole('alert')).toContainText('Nothing changed, and your agents keep working. Your Inbox still shows what waits for you.');
    await expectAccessible(page);
    await page.unroute('**/v1/assignments*');
    await page.getByRole('button', {name: 'Try again'}).click();
    await expect(page.locator('.page-head .context')).toHaveText('4 open for you and Claude Cowork: 3 items and 1 step in 2 projects');
  });
});
