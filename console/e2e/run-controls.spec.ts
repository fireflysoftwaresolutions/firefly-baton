import type {Page} from '@playwright/test';
import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

// The run controls (docs/design/run-view.md, Run controls; D1122 to D1125) with Lea's console sign-in session, which
// works in no project (D654): Start a run… on Work's header, Start step 6 in the Run view, and Carry into a session…
// on her orphaned run Fee table refresh, which goes only into a live session of hers in EU fee launch (D655).

const FEE_REFRESH = '/runs/run_01jfb0q4z6x8n2m4k6h8g0fee1';
const sent = (page: Page, path: RegExp) => page.waitForRequest((request) => request.method() === 'POST' && path.test(new URL(request.url()).pathname));

test.describe('The run controls', () => {
  test.skip(realServer, 'The run controls run on the fixture world until the server seeds the same moment.');

  test('AC-453: from her console sign-in session Lea starts DE fee check from Work’s header and step 6 from the Run view, and Fee table refresh goes into no session of hers in Payments', async ({page, world, consoleErrors}) => {
    await world('run-controls', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');

    // startRun naming EU fee launch, from Work's header.
    await page.getByRole('button', {name: 'Start a run…'}).click();
    const start = page.getByRole('dialog', {name: 'Start a run in EU fee launch?'});
    await start.getByLabel('What is it for?').fill('DE fee check');
    const startRun = sent(page, /^\/v1\/runs$/);
    await start.getByRole('button', {name: 'Start the run'}).click();
    expect((await startRun).postDataJSON()).toEqual({goal: 'DE fee check', project: 'prj_eu_fee_launch'});
    await expect(page).toHaveURL(/\/runs\/run_01jfb0q4z6x8n2m4k6h8g0dfc1$/);
    await expect(page.getByRole('heading', {level: 1, name: 'DE fee check'})).toBeVisible();
    await expect(page.locator('bt-toasts').getByRole('status')).toHaveText('Started DE fee check in EU fee launch.');
    // Stored in EU fee launch, running in her console session until she carries it.
    await expect(page.locator('bt-page-head')).toContainText('EU fee launch');
    await expect(page.locator('.run-carry .what')).toHaveText('DE fee check runs in your console session. Carry it into a session of EU fee launch so your agent works on it.');

    // transitionStep start for step 6, hers and pending with its dependencies done, from the Run view.
    await page.goto('/items/RS-ii8vx2k4m9pq/run?step=6');
    const six = page.locator('#step-6');
    await expect(six.locator('.waits')).toHaveText('Ready for you. Start it here, or ask your agent to start step 6.');
    await expect(six.locator('bt-command code')).toHaveText('baton step start stp_01jfb0q4z6x8n2m4k6h8g0s006');
    const startStep = sent(page, /\/v1\/runs\/run_01jfb0q4z6x8n2m4k6h8g0f2b1\/steps\/stp_01jfb0q4z6x8n2m4k6h8g0s006\/transitions$/);
    await six.getByRole('button', {name: 'Start step 6, Fact check'}).click();
    expect((await startStep).postDataJSON()).toEqual({event: 'start'});
    await expect(page.locator('bt-toasts').getByRole('status')).toHaveText('Started step 6, Fact check.');
    await expect(six.locator('summary .state bt-state-chip').first()).toHaveText('Running');
    await expect(six.locator('.waits')).toHaveText(/^Yours, since \d\d:\d\d\. Ask your agent to work on it, or close it here with Move step 6 when it is done\.$/);
    await expect(page.locator('.status-line .now')).toHaveText('Now 6. Fact check');
    await expect(six.locator(':scope > details > summary')).toBeFocused();
    await expect(six.getByRole('button', {name: 'Move step 6, Fact check'})).toBeVisible();

    // carryRun of Fee table refresh: her Claude Code session on lea-mbp works in Payments, so it is not offered.
    await page.goto(FEE_REFRESH);
    await expect(page.locator('.status-line bt-state-chip')).toHaveText('Orphaned');
    await expect(page.locator('.run-carry .what')).toHaveText('Nothing runs Fee table refresh: its session, Claude Code on lea-mbp, ended on Dec 19 at 17:05. Carry it into a session of EU fee launch to go on.');
    await page.getByRole('button', {name: 'Carry into a session…'}).click();
    const carry = page.getByRole('dialog', {name: 'Carry Fee table refresh into a session?'});
    await expect(carry.locator('input[value="ses_lea_cowork"]')).toBeChecked();
    await expect(carry.locator('input[value="ses_lea_cc"]')).toBeDisabled();
    await expect(carry.locator('label', {has: page.locator('input[value="ses_lea_cc"]')})).toContainText('Works in Payments.');
    await expect(carry.getByRole('button', {name: 'Carry into Claude Cowork'})).toBeVisible();
    await expectAccessible(page);
    await carry.getByRole('button', {name: 'Keep it orphaned'}).click();
    await expect(carry).toBeHidden();
    await expect(page.locator('.status-line bt-state-chip')).toHaveText('Orphaned');
    expect(consoleErrors).toEqual([]);
  });

  test('AC-453: a second Start a run is refused, names the run her console session runs, and opens it', async ({page, world}) => {
    await world('run-controls', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    const startRun = async (goal: string) => {
      await page.getByRole('button', {name: 'Start a run…'}).click();
      const dialog = page.getByRole('dialog', {name: 'Start a run in EU fee launch?'});
      await dialog.getByLabel('What is it for?').fill(goal);
      await dialog.getByRole('button', {name: 'Start the run'}).click();
      return dialog;
    };
    await startRun('DE fee check');
    await expect(page).toHaveURL(/\/runs\/run_01jfb0q4z6x8n2m4k6h8g0dfc1$/);

    // Her console sign-in session runs DE fee check now: baton refuses a second run in it.
    await page.goto('/projects/acme/eu-fee-launch/work');
    const refused = await startRun('NL fee check');
    await expect(refused.getByRole('alert')).toHaveText('Your console session already runs DE fee check. Carry it into a session of EU fee launch first, then start this one. Open DE fee check');
    await refused.getByRole('link', {name: 'Open DE fee check'}).click();
    await expect(refused).toBeHidden();
    await expect(page).toHaveURL(/\/runs\/run_01jfb0q4z6x8n2m4k6h8g0dfc1$/);
    await expect(page.getByRole('heading', {level: 1, name: 'DE fee check'})).toBeVisible();
    // The browser logs the refused request (409) itself; the page shows nothing else.
  });

  test('AC-453: a carry into her Claude Code session after it moved to Payments is refused, says why, and leaves Fee table refresh orphaned', async ({page, world}) => {
    await world('run-controls-stale', 'lea');
    await signIn(page, FEE_REFRESH);
    await page.getByRole('button', {name: 'Carry into a session…'}).click();
    const carry = page.getByRole('dialog', {name: 'Carry Fee table refresh into a session?'});
    // The list is older than the session's move: it still shows it in EU fee launch, coding sessions first.
    await expect(carry.locator('input[value="ses_lea_cc"]')).toBeChecked();
    const carried = sent(page, /\/v1\/runs\/run_01jfb0q4z6x8n2m4k6h8g0fee1:carry$/);
    await carry.getByRole('button', {name: 'Carry into Claude Code on lea-mbp'}).click();
    expect((await carried).postDataJSON()).toEqual({session: 'ses_lea_cc'});
    await expect(carry.getByRole('alert')).toHaveText('Fee table refresh belongs to EU fee launch, and Claude Code on lea-mbp works in Payments. Carry it into a session of EU fee launch.');
    await expect(carry.locator('input[value="ses_lea_cc"]')).toBeDisabled();
    await carry.getByRole('button', {name: 'Keep it orphaned'}).click();
    await expect(page.locator('.status-line bt-state-chip')).toHaveText('Orphaned');
    // The browser logs the refused request (409) itself; the page shows nothing else.
  });

  test('AC-456: the Run view offers her Claude Code session in EU fee launch as the carry’s target and carries Fee table refresh into it', async ({page, world, consoleErrors}) => {
    await world('run-controls-carry', 'lea');
    await signIn(page, FEE_REFRESH);
    await page.getByRole('button', {name: 'Carry into a session…'}).click();
    const carry = page.getByRole('dialog', {name: 'Carry Fee table refresh into a session?'});
    await expect(carry.locator('input[value="ses_lea_cc"]')).toBeChecked();
    await expect(carry.locator('fieldset', {hasText: 'Your sessions in EU fee launch'})).toContainText('Claude Code on lea-mbp');
    const carried = sent(page, /\/v1\/runs\/run_01jfb0q4z6x8n2m4k6h8g0fee1:carry$/);
    await carry.getByRole('button', {name: 'Carry into Claude Code on lea-mbp'}).click();
    expect((await carried).postDataJSON()).toEqual({session: 'ses_lea_cc'});
    await expect(carry).toBeHidden();
    await expect(page.locator('bt-toasts').getByRole('status')).toHaveText('Carried Fee table refresh into Claude Code on lea-mbp.');
    await expect(page.locator('.status-line bt-state-chip')).toHaveText('Running');
    await expect(page.locator('.run-carry')).toHaveCount(0);
    await expect(page.locator('.status-line')).toBeFocused();
    expect(consoleErrors).toEqual([]);
  });

  test('moves a running step from the keyboard: Move step 6 opens on its first move, and Block asks what it waits for', async ({page, world}) => {
    await world('run-controls', 'lea');
    await signIn(page, '/items/RS-ii8vx2k4m9pq/run?step=6');
    const six = page.locator('#step-6');
    await six.getByRole('button', {name: 'Start step 6, Fact check'}).click();
    const move = six.getByRole('button', {name: 'Move step 6, Fact check'});
    await move.focus();
    await page.keyboard.press('ArrowDown');
    // The menu's items: menuitem where the browser infers it from focusgroup, else the role the fallback sets.
    const item = (name: string) => page.locator('#move-menu-6 button', {hasText: name});
    await expect(item('Close step 6…')).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expect(item('Block step 6…')).toBeFocused();
    await page.keyboard.press('Enter');
    const block = page.getByRole('dialog', {name: 'Block step 6, Fact check?'});
    await block.getByLabel('What does it wait for?').fill('Lea’s decision on Italy');
    const blocked = sent(page, /\/transitions$/);
    await block.getByRole('button', {name: 'Block step 6'}).click();
    expect((await blocked).postDataJSON()).toEqual({event: 'block', reason: 'Lea’s decision on Italy'});
    await expect(page.locator('bt-toasts').getByRole('status')).toHaveText('Blocked step 6. Its row says what it waits for.');
    await expect(six.locator('summary .state bt-state-chip').first()).toHaveText('Blocked');
    await expect(move).toBeFocused();
  });
});
