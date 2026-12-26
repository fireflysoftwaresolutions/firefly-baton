import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

// The Run view and the inbox's step approval (docs/design/run-view.md) on the market research run of EU fee
// benchmarks: running at 10:42 with Ben Okafor's Claude Cowork on Fact check, and its last step waiting for Lea.
test.describe('A run', () => {
  test.skip(realServer, 'The run flows run on the fixture world until the server seeds the same moment.');

  test('answers where the run stands and who has the open step, with the closed steps folded above it', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/items/RS-ii8vx2k4m9pq/run');
    await expect(page.getByRole('heading', {level: 1, name: 'EU fee benchmarks'})).toBeVisible();
    await expect(page.getByRole('navigation', {name: 'Views of the item'}).getByRole('link', {name: 'Run'})).toHaveAttribute('aria-current', 'page');
    const status = page.locator('.status-line');
    await expect(status.locator('.counts')).toHaveText('3 of 6 steps done · 2 skipped');
    await expect(status.locator('.now')).toHaveText('Now 6. Fact check');
    await expect(page.locator('.run-facts')).toContainText('Follows Market and desk research, version 1');
    await expect(page.locator('.run-facts')).toContainText('started by Lea Park on Dec 18 · owned by Ana Ruiz');
    await expect(page.locator('.fold > details > summary')).toContainText('Steps 1 to 5 · 3 done, 2 skipped');
    const six = page.locator('#step-6');
    await expect(six.locator('.waits')).toHaveText('Ben Okafor is on it with Claude Cowork, since 10:05.');
    await expect(six.locator('summary .fact')).toHaveText('Since 10:05');
    // Where each outcome leads, as the server names the run's steps.
    await expect(six.locator('.parts dt', {hasText: 'Closes as'}).locator('xpath=following-sibling::dd[1]').locator('p')).toHaveText(['Done, then 7. Write the report', 'Changes requested, back to 5. Extract findings with citations']);
    await expect(six.locator('.marks li')).toHaveText(['Source changed DE fees', 'Source missing FR fees']);
    await expect(page.locator('#step-7 .who')).toHaveText('Nobody yet (writing)');
    // Read-only: no command and no amber button for a reader the steps do not wait for (D94).
    await expect(page.locator('bt-run-view .btn.primary')).toHaveCount(0);
    await expect(page.locator('bt-run-view bt-command')).toHaveCount(0);
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('opens the step its address names and moves focus to it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/items/RS-ii8vx2k4m9pq/run?step=4');
    await expect(page.locator('#step-4 > details')).toHaveAttribute('open', '');
    await expect(page.locator('#step-4 > details > summary')).toBeFocused();
    await expect(page.locator('#step-4 .fact')).toHaveText('“Every corpus entry was screened when it was added.” Ana Ruiz');
    // The closed steps around it say when they closed, and how when it was more than done.
    await expect(page.locator('#step-1 .fact')).toHaveText('Closed Dec 18, approved by Omar Haddad');
    await expect(page.locator('#step-3 .fact')).toHaveText('Closed Dec 19');
    await expect(page.locator('#step-5 .fact')).toHaveText('Closed today at 09:40');
  });

  test('never scrolls sideways on a phone', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/items/RS-ii8vx2k4m9pq/run');
    await expect(page.locator('#step-6 .waits')).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });

  test('shows a run ended before its steps closed as Ended, with who ended it and why', async ({page, world, consoleErrors}) => {
    await world('run-ended', 'lea');
    await signIn(page, '/runs/run_01jfb0q4z6x8n2m4k6h8g0f2b1');
    await expect(page.getByRole('heading', {level: 1, name: 'EU fee benchmarks'})).toBeVisible();
    await expect(page.locator('header .idline')).toHaveText(/Research\s*·\s*RS-ii8vx2k4m9pq\s*·\s*In progress\s*·?\s*Ana Ruiz with Claude · due Jan 9/);
    await expect(page.locator('.status-line bt-state-chip')).toHaveText('Ended');
    await expect(page.locator('.run-ended')).toHaveText('Ended today at 10:20 by Ana Ruiz before its steps closed: “The client paused the study until February.”');
    // What it left open folds under one row, closed, and nothing opens by itself: nobody is on those steps now.
    const leftOpen = page.locator('.fold > details > summary', {hasText: 'Steps 6 to 8, left open'});
    await expect(leftOpen).toBeVisible();
    await expect(page.locator('.step > details[open]')).toHaveCount(0);
    await leftOpen.focus();
    await page.keyboard.press('Enter');
    await expect(page.locator('#step-6 .fact')).toHaveText('Left open when the run ended');
    await expect(page.locator('#step-6 .state bt-state-chip')).toHaveText(['Running', 'Source changed']);
    await page.locator('#step-6 > details > summary').click();
    await expect(page.locator('#step-6 .parts')).not.toContainText('Closes as');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });
});

test.describe('AC-276: an approver reads the marks and their own inputs before approving a step', () => {
  test.skip(realServer, 'The approval flow runs on the fixture world until the server seeds the same moment.');

  test('the inbox shows the marks line, then the inputs line, then the evidence; the Run view sends the approver there', async ({page, world, consoleErrors}) => {
    await world('run-approval', 'lea');
    // The Run view: only the approver gets the line and the one amber button.
    await signIn(page, '/items/RS-ii8vx2k4m9pq/run');
    const eight = page.locator('#step-8');
    await expect(eight.locator('.waits')).toHaveText('Waits for your approval.');
    await expect(page.locator('.status-line .counts')).toHaveText('5 of 6 steps done · 2 skipped');
    await expect(page.locator('.status-line .now')).toHaveText('Now 8. Review and approve');
    const open = eight.getByRole('link', {name: 'Open it in your inbox'});
    await expect(page.locator('bt-run-view .btn.primary')).toHaveCount(1);
    await open.click();

    // The inbox's step approval: marks first, then the evidence (the order AC-276 checks).
    await expect(page.getByRole('heading', {name: 'Approve step 8 of EU fee benchmarks?'})).toBeVisible();
    const detail = page.locator('bt-step-approval');
    await expect(detail.locator('.sub').first()).toHaveText('Review and approve · Market and desk research, version 1 · Open the run at step 8');
    const marks = detail.locator('.marks-banner');
    const evidence = detail.locator('fieldset.evidence');
    await expect(marks).toHaveText('Uses 1 finding whose source changed: DE fees.');
    await expect(evidence.getByRole('checkbox')).toBeChecked();
    await expect(evidence).toContainText('Peer review of EU fee report.docx · Ben Okafor · Claude Cowork · passed');
    // AC-276, AC-427: what the approver wrote of the step's inputs, between the marks and the evidence.
    await expect(detail.locator('.wrote')).toHaveText('You wrote none of its inputs.');
    const order = await detail.evaluate((root) => ['.marks-banner', '.wrote', 'fieldset.evidence'].map((selector) => root.querySelector(selector)!.getBoundingClientRect().top));
    expect(order).toEqual([...order].sort((a, b) => a - b));
    await expectAccessible(page, 'bt-inbox-detail');

    await detail.getByRole('button', {name: 'Approve'}).click();
    await expect(page.getByText('Approved step 8 of EU fee benchmarks.')).toBeVisible();

    // The run reads the approval: step 8 closed, approved by Lea, the run done.
    await page.goto('/items/RS-ii8vx2k4m9pq/run?step=8');
    await expect(page.locator('.status-line bt-state-chip')).toHaveText('Done');
    await expect(page.locator('#step-8 .fact')).toHaveText('Closed today at 10:42, approved by Lea Park');
    expect(consoleErrors).toEqual([]);
  });

  test('another reader sees whose approval the step waits for, and no button', async ({page, world}) => {
    await world('run-approval', 'ben');
    await signIn(page, '/items/RS-ii8vx2k4m9pq/run');
    await expect(page.locator('#step-8 .waits')).toHaveText('Waits for Lea Park’s approval.');
    await expect(page.locator('bt-run-view .btn.primary')).toHaveCount(0);
  });

  test('rejecting needs a reason the writer can act on', async ({page, world}) => {
    await world('run-approval', 'lea');
    await signIn(page, '/inbox/inb_01jfb0q4z6x8n2m4k6h8g0ap08');
    await page.locator('bt-step-approval').getByRole('button', {name: 'Reject…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Reject step 8?'});
    await dialog.getByRole('textbox').fill('Too short');
    await dialog.getByRole('textbox').blur();
    await expect(dialog).toContainText('Write at least 10 characters, so the writer knows what to change.');
    await expect(dialog.getByRole('button', {name: 'Reject'})).toBeDisabled();
    await dialog.getByRole('textbox').fill('The DE figure must be checked against the new fee table.');
    await dialog.getByRole('button', {name: 'Reject'}).click();
    await expect(page.getByText('Rejected step 8 of EU fee benchmarks. It closes as Changes requested.')).toBeVisible();
  });
});

test.describe('AC-281: a run pinned to a withdrawn playbook version says so and links the version that fixed it', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds a run on a withdrawn version.');

  test('the Run view says the version is withdrawn, links its fix, and says when and why', async ({page, world, consoleErrors}) => {
    await world('run-withdrawn', 'lea');
    await signIn(page, '/items/RS-ii8vx2k4m9pq/run');
    const facts = page.locator('bt-run-view .run-facts');
    await expect(facts).toContainText('Follows Vendor due diligence, version 1, which is withdrawn and fixed by version 2');
    await expect(facts.getByRole('link', {name: 'version 2'})).toHaveAttribute('href', '/org/work-types/playbooks/org/vendor-due-diligence');
    const line = page.locator('bt-run-view .run-withdrawn');
    await expect(line.locator('.what')).toHaveText('Withdrawn on Dec 20; this run stays on version 1, as its steps say.');
    await expect(line.locator('bt-authored-text')).toContainText('Step 2 asked for a legal review the vendor team does not do.');
    await expectAccessible(page, 'bt-run-view');
    expect(consoleErrors).toEqual([]);
  });
});
