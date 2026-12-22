import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Inbox', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same inbox.');

  test('gives a research handoff to the receiver’s Cowork session, the only session they have live there', async ({page, world, isMobile}) => {
    await world('full', 'ben');
    await signIn(page, '/inbox/inb_study');
    const detail = page.locator('dialog.sheet');
    await expect(detail.getByRole('heading', {name: 'Handoff from Lea Park'})).toBeVisible();
    const carries = detail.locator('.carries');
    await expect(carries).toContainText('Market sizing/Europe in EU fee study.docx');
    await expect(carries).toContainText('question:eu-fees-de');
    const pick = detail.getByRole('group', {name: 'Give the claims to'});
    await expect(pick.getByRole('radio', {name: /Claude Cowork/})).toBeChecked();
    await expect(detail.locator('.outcome')).toContainText('Market sizing/Europe in EU fee study.docx and question:eu-fees-de');
    await detail.getByRole('button', {name: 'Accept handoff'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Accepted.'})).toContainText('Market sizing/Europe in EU fee study.docx');
  });

  test('lists what waits, newest first, then what is for information', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/inbox');
    await expect(page.locator('.answer')).toHaveText(/^9 things wait for you; .+ ends first, at 12:00$/);
    await expect(page.locator('.card.list h2')).toHaveText(['Waiting for you', 'For your information']);
    const waiting = page.getByRole('region', {name: 'Waiting for you'}).locator('a.row-link');
    await expect(waiting).toHaveCount(9);
    await expect(waiting.first()).toHaveAttribute('href', '/inbox/inb_eu_request');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('accepts a handoff, giving the claims to the latest coding session', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/inbox/inb_handoff');
    const detail = page.locator('dialog.sheet');
    await expect(detail.getByRole('heading', {name: 'Handoff from Ana Ruiz'})).toBeVisible();
    await expect(detail.getByText('Seen', {exact: true})).toBeVisible();
    // What it carries: the run by its headline, and the claims as riding in the handoff rather than on a lease.
    const carries = detail.locator('.carries');
    await expect(carries).toContainText('Run “Refunds split”');
    await expect(carries.locator('bt-claim-bar').first()).toContainText('in a handoff to you until');
    const pick = detail.getByRole('group', {name: 'Give the claims to'});
    await expect(pick.getByRole('radio', {name: /Claude Code on lea-mbp/})).toBeChecked();
    await expect(pick).toContainText('A chat does not work in your checkout. Its claims end 10 minutes after its last call to baton.');
    await expect(detail.locator('.outcome')).toContainText('When you accept, Claude Code on lea-mbp holds src/api/** and docs/refunds.md with new tokens');
    await expect(detail.locator('.outcome')).toContainText('Ben Okafor keeps waiting for src/api/users.py, now behind you.');
    await pick.getByRole('radio', {name: /Claude \(connector\)/}).check();
    await expect(detail.locator('.outcome')).toContainText('When you accept, your Claude chat holds src/api/** and docs/refunds.md while you use it.');
    await pick.getByRole('radio', {name: /Claude Code on lea-mbp/}).check();
    await detail.getByRole('button', {name: 'Accept handoff'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Accepted.'})).toHaveText('Accepted. Claude Code on lea-mbp holds src/api/** and docs/refunds.md now.');
    // The sheet moves on to the next item that waits (D167), its heading focused so a screen reader names it.
    await expect(page).toHaveURL(/\/inbox\/inb_approval$/);
    await expect(detail.locator('#detail-title')).toBeFocused();
  });

  test('declines a handoff with a reason and says where the claims go', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/inbox/inb_handoff');
    const detail = page.locator('dialog.sheet');
    await detail.getByRole('button', {name: 'Decline…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Decline Ana Ruiz’s handoff?'});
    await expect(dialog.locator('.consequences li')).toHaveText([
      'Ana’s session is live, so src/api/** and docs/refunds.md go back to it with new tokens.',
      'Ben Okafor keeps waiting for src/api/users.py, behind Ana.',
      'Refunds API and its run stay with Ana.',
    ]);
    await dialog.getByLabel('Why are you declining? Ana sees this.').fill('I am on the export paging until Friday.');
    await dialog.getByRole('button', {name: 'Decline handoff'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Declined.'})).toHaveText('Declined. The claims went back to Ana Ruiz’s session.');
  });

  test('decides with the recommended option preselected', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/inbox/inb_decision');
    const detail = page.locator('dialog.sheet');
    const options = detail.getByRole('group', {name: 'Round JPY refunds up or down?'});
    await expect(options.getByRole('radio', {name: /Round half to even/})).toBeChecked();
    await expect(options).toContainText('Recommended');
    await options.getByRole('radio', {name: /Round half up/}).check();
    await detail.getByRole('button', {name: 'Decide'}).click();
    await expect(page.locator('bt-toasts').getByRole('status')).toHaveText('Decided: A.');
    await expect(page).toHaveURL(/\/inbox\/inb_request$/);
    await expect(detail.getByRole('heading', {name: 'Cara Lind asks for src/ledger/export.py'})).toBeFocused();
  });

  test('answers a request to take work from the board’s Needs you, then opens the next ask', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/board?project=acme/eu-fee-launch');
    const card = page.getByRole('region', {name: 'Needs you'}).locator('article').filter({hasText: 'Ana asks to take Source review for FR fees'});
    await card.getByRole('link', {name: 'Answer'}).click();
    await expect(page).toHaveURL(/\/inbox\/inb_eu_take$/);
    const detail = page.locator('dialog.sheet');
    await expect(detail.getByRole('heading', {name: 'Ana Ruiz asks to take Source review for FR fees'})).toBeVisible();
    await expect(detail.locator('.facts')).toContainText('You own its plan');
    await expectAccessible(page);
    await detail.getByRole('button', {name: 'Decline…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Decline Ana Ruiz’s request to take Source review for FR fees?'});
    await dialog.getByLabel('Why are you declining? Ana sees this.').fill('Raj starts the FR review on Monday.');
    await dialog.getByRole('button', {name: 'Decline the request'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Declined.'})).toHaveText('Declined. Ana Ruiz sees your reason in the inbox.');
    await expect(page).toHaveURL(/\/inbox\/inb_eu_decision$/);
    await expect(detail.locator('#detail-title')).toBeFocused();
    await expect(page.getByRole('region', {name: 'Waiting for you'}).locator('a.row-link[href="/inbox/inb_eu_take"]')).toHaveCount(0);
    expect(consoleErrors).toEqual([]);
  });

  test('closes the sheet after the last answer and says nothing else waits', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/inbox/inb_team');
    const detail = page.locator('dialog.sheet');
    await expect(detail.getByRole('button', {name: 'Take it'})).toBeVisible();
    // The team assignment is the newer of Ben's two asks; the handoff under it is the one left.
    await detail.getByRole('button', {name: 'Take it'}).click();
    await expect(page).toHaveURL(/\/inbox\/inb_study$/);
    await detail.getByRole('button', {name: 'Accept handoff'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Accepted.'})).toContainText('Nothing else waits for you.');
    await expect(detail).toBeHidden();
    await expect(page).toHaveURL(/\/inbox$/);
    // Focus comes back to the list, on its first row.
    await expect(page.locator('.inbox-lists a.row-link').first()).toBeFocused();
  });

  test('hands a claim over to the member who asked for it', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The hand-over dialog is the same on a phone; it runs once, on desktop.');
    await world('full', 'lea');
    await signIn(page, '/inbox/inb_request');
    const detail = page.locator('dialog.sheet');
    await expect(detail.getByRole('heading', {name: 'Cara Lind asks for src/ledger/export.py'})).toBeVisible();
    await detail.getByRole('button', {name: 'Hand it over…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Hand src/ledger/export.py to Cara Lind?'});
    await expect(dialog.locator('.consequences li').first()).toHaveText('Cara Lind gets src/ledger/export.py when Cara accepts. Your session, Claude Code on lea-mbp, keeps it until then.');
    await dialog.getByLabel('Current state for Cara (optional)').fill('Cursor paging is done up to page 3.');
    await dialog.getByRole('button', {name: 'Hand it over'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Handed over.'})).toHaveText('Handed over. Cara Lind gets src/ledger/export.py when Cara accepts.');
  });

  test('shows the plan approval command instead of an answer', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'Covered on desktop.');
    await world('full', 'lea');
    await signIn(page, '/inbox/inb_plan');
    const detail = page.locator('dialog.sheet');
    await expect(detail).toContainText('The console does not approve plans yet.');
    await expect(detail.locator('bt-command code')).toHaveText('baton plan approve P-ii8hmdz02jjq --version 5');
    await expect(detail.getByRole('button', {name: 'Answer'})).toHaveCount(0);
  });

  test('says nothing waits, and what to do when the inbox cannot load', async ({page, world}) => {
    await world('empty', 'lea');
    await signIn(page, '/inbox');
    await expect(page.locator('.answer')).toHaveText('Nothing waits for you');
    await expect(page.getByRole('heading', {name: 'What arrives here'})).toBeVisible();
    await page.route('**/v1/inbox?*', (route) =>
      route.fulfill({status: 500, contentType: 'application/problem+json', body: JSON.stringify({type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 500})}),
    );
    await page.reload();
    await expect(page.getByRole('alert')).toContainText('Handoffs and requests still end on time. Answer them from your agent or the CLI if this lasts.');
  });
});
