import {FIXTURE, emitLive, expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Live board', () => {
  test.skip(realServer, 'The board flows run on the fixture world until the server seeds the same moment.');

  test('shows research work first: a Cowork session holding a document section, a dataset and questions', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/fee-pricing');
    await expect(page.getByRole('heading', {level: 1, name: 'Board'})).toBeVisible();
    await expect(page.locator('.answer')).toContainText('Fee pricing study');
    const ben = page.getByRole('button', {name: /Claude Cowork \(connector\)/}).first();
    await expect(ben).toBeVisible();
    const bars = page.locator('bt-claim-bar');
    await expect(bars.filter({hasText: 'Sources/DE in EU fee study.docx'})).toHaveCount(1);
    await expect(bars.filter({hasText: 'sales.orders (region=EU)'})).toHaveCount(1);
    await expect(bars.filter({hasText: 'question:eu-fees-fr'})).toHaveCount(1);
    // A research session's line talks about its work, not about branches or commits.
    await expect(page.locator('bt-session-line').filter({hasText: 'Claude Cowork'})).not.toContainText(/branch|commit/i);
    await expect(page.locator('.answer')).not.toContainText('src/');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('answers who works on what and who is in someone’s way', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/payments');
    await expect(page.getByRole('heading', {level: 1, name: 'Board'})).toBeVisible();
    await expect(page.locator('.answer')).toHaveText(
      '4 people and 6 agent sessions work in Payments. Your Claude Code session on lea-mbp asked for src/ledger/0043_export_cursor.sql, which Ben Okafor holds.',
    );
    await expect(page.getByRole('heading', {level: 3})).toHaveText(['Ana Ruiz', 'Ben Okafor', 'Lea Park (you)', 'Cara Lind']);
    const needs = page.getByRole('region', {name: 'Needs you'});
    await expect(needs.locator('li .grow')).toHaveText([
      'Your Claude Code session on lea-mbp asked for src/ledger/0043_export_cursor.sql. Ben Okafor holds it, as part of src/**/*.sql, until 11:10.',
      'Ana Ruiz handed you “Refunds API” with 2 claims. It expires at 02:00 (in 15 h).',
      'Cara Lind asks you to hand over src/ledger/export.py. Due 12:00.',
    ]);
    await expect(needs.getByRole('link')).toHaveText(['Open the claims map', 'Open in inbox', 'Answer', '3 more wait in your inbox. The first is Ben Okafor’s decision.']);

    await expect(page.getByRole('button', {name: /^src\/api\/\*\*\s*,\s*held by Ana Ruiz/}).locator('.meta')).toHaveText(
      /^Exclusive\s*·\s*,?\s*in a handoff to you until Dec 22, 02:00\s*·\s*,?\s*1 waiting$/,
    );
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('opens a session in a sheet beside the board and ends it with a reason', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/payments');
    const line = page.getByRole('button', {name: /^Active\s*,\s*Claude Code on ana-mbp/});
    await line.focus();
    await page.keyboard.press('Enter');
    const sheet = page.getByRole('dialog', {name: 'Claude Code on ana-mbp'});
    await expect(sheet).toBeVisible();
    await expect(page).toHaveURL(/session=ses_ana_cc/);
    // Ana's claims ride in her handoff to Lea: the sheet says so instead of their session leases.
    await expect(sheet.locator('bt-claim-bar').first()).toContainText('in a handoff to you until');
    await expect(sheet.getByRole('definition').filter({hasText: 'renews with'})).toContainText('claims in a handoff follow the handoff instead, until');
    if (!isMobile) await expect(page.locator('main')).toHaveCSS('margin-right', '440px');
    await sheet.getByRole('button', {name: 'End session…'}).click();
    const dialog = page.getByRole('dialog', {name: 'End Ana Ruiz’s session on ana-mbp?'});
    await expect(dialog).toBeVisible();
    await expect(dialog.locator('.consequences li').first()).toHaveText(
      'Its 2 claims stay in Ana’s handoff to you: they no longer depend on Ana’s session. If nobody accepts by Dec 22, 02:00, they are released and Ben Okafor, 1st waiting, gets src/api/users.py.',
    );
    const end = dialog.getByRole('button', {name: 'End session'});
    await expect(end).toBeDisabled();
    await dialog.getByLabel('Reason (shown to Ana Ruiz)').fill('Laptop left at the office, session stuck');
    await end.click();
    await expect(page.getByRole('status').filter({hasText: 'Session ended.'})).toHaveText('Session ended. Its 2 claims stay in Ana’s handoff to you.');
    await expect(page.getByRole('button', {name: /^Active\s*,\s*Claude Code on ana-mbp/})).toHaveCount(0);
  });

  test('breaks a claim from its sheet, naming what the waiter gets', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/payments');
    await page.getByRole('button', {name: /^src\/api\/\*\*\s*,\s*held by Ana Ruiz/}).click();
    const sheet = page.getByRole('dialog', {name: 'src/api/**'});
    await expect(sheet).toContainText('Ben Okafor');
    await sheet.getByRole('button', {name: 'Break claim…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Break Ana Ruiz’s claim on src/api/**?'});
    await expect(dialog).toContainText('Ana’s session is active now');
    await expect(dialog.locator('.consequences')).toContainText('Ana’s fencing token 70 stops working at once');
    await expect(dialog.locator('.consequences')).toContainText('Ana’s files are not changed; only the claim ends.');
    await expect(dialog.locator('.consequences')).toContainText('Ben Okafor, 1st of 1 waiting, gets src/api/users.py right away.');
    await dialog.getByLabel(/^Reason/).fill('Ana is out today and Ben needs the refund handler.');
    const breakButton = dialog.getByRole('button', {name: 'Break claim'});
    await expect(breakButton).toBeDisabled();
    await dialog.getByLabel('Break it even though Ana’s session is active').check();
    await breakButton.click();
    await expect(page.getByRole('status').filter({hasText: 'Claim broken.'})).toHaveText('Claim broken. Ben Okafor holds src/api/users.py now.');
  });

  test('updates in place when the live stream says a claim changed', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/payments');
    await expect(page.locator('bt-live-status').filter({visible: true}).first()).toHaveText('Live');
    const before = await page.locator('.answer').textContent();
    await page.request.post(`${FIXTURE}/__fixture/reset`, {data: {scenario: 'empty', reader: 'lea'}});
    await emitLive(page, 'session.ended', 'session:ses_ana_cc', 'prj_payments');
    await expect(page.locator('.answer')).not.toHaveText(before ?? '');
    await expect(page.locator('.answer')).toHaveText('No one is working in Payments right now.');
  });

  test('says what to do when the board cannot load, and when there is nothing yet', async ({page, world}) => {
    await world('error', 'lea');
    await signIn(page, '/board?project=acme/payments');
    await expect(page.getByRole('alert')).toContainText('baton could not load the board. Your agents keep working; the board retries in 10 seconds.');
    await world('empty', 'lea');
    await page.getByRole('button', {name: 'Retry now'}).click();
    await expect(page.getByRole('heading', {name: 'How sessions get here'})).toBeVisible();
    await expect(page.getByText('baton hooks install')).toBeVisible();
  });

  test('names the All projects scope as a filter an admin can remove to go back to the switcher’s project', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/board');
    const applied = page.getByRole('list', {name: 'Filters applied'});
    await expect(applied).toContainText('Project: All projects');
    await applied.getByRole('button', {name: 'Remove the filter Project: All projects'}).click();
    // The switcher's project is the reader's first: the Fee pricing study.
    await expect(page).toHaveURL(/project=acme%2Ffee-pricing|project=acme\/fee-pricing/);
    await expect(page.locator('.answer')).toContainText('Fee pricing study');
    await expect(page.getByRole('list', {name: 'Filters applied'})).toHaveCount(0);
  });

  test('keeps the header inside a phone screen while the inbox count shows', async ({page, world}, info) => {
    test.skip(info.project.name !== 'phone', 'The header changes below 760 px.');
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/payments');
    const header = page.getByRole('banner');
    await expect(header.getByRole('link', {name: /^Inbox, \d+ waiting$/})).toBeInViewport({ratio: 1});
    await expect(header.getByRole('button', {name: 'Lea Park, person menu'})).toBeInViewport({ratio: 1});
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()?.width);
  });
});
