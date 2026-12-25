import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

// Acme's surfaces and whom a refused agent's member is told to ask (console.md, D567, D568, D571, D572; R38.25): Lea
// sets it on Agents and devices, and every member reads it on My agents while a surface is off.
test.describe('Surfaces, and whom to ask', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same surfaces.');

  test('Lea saves a contact that has its own period, and each place she reads it ends with one period (AC-450)', async ({page, world, consoleErrors}) => {
    await world('surfaces-connectors-off', 'lea');
    await signIn(page, '/org/devices');
    const section = page.locator('bt-surfaces');
    await expect(section.getByRole('heading', {name: 'Surfaces', exact: true})).toBeVisible();
    await expect(section.locator('.surface-row .surface-name')).toHaveText(['Claude connectors', 'ChatGPT app', 'API and SDK tokens']);
    await expect(section.locator('.surface-row .chip')).toHaveText(['Off', 'Off', 'On']);
    await expect(section.getByRole('radio', {name: 'The console · default'})).toBeChecked();
    await section.getByRole('radio', {name: 'A contact you write'}).check();
    await section.getByRole('textbox', {name: 'Contact'}).fill('the IT service desk.');
    await expect(section.locator('.preview-title')).toHaveText('What a member’s Claude agent is told now');
    await expect(section.locator('.preview blockquote')).toHaveText('Claude connectors are turned off for Acme. Acme says whom to ask: the IT service desk.');
    await expect(section.locator('.savebar')).toContainText('Whom to ask changed: A contact you write');
    await expectAccessible(page);
    await section.getByRole('button', {name: 'Save whom to ask…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Change whom to ask?'});
    await expect(dialog.locator('.consequences li').first()).toHaveText('From now on, a member whose agent is refused is told: “Acme says whom to ask: the IT service desk.”');
    await dialog.getByLabel('Why (shown in Acme’s journal)').fill('Send surface requests to the desk');
    await dialog.getByRole('button', {name: 'Save whom to ask'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Whom to ask saved.'})).toHaveText('Whom to ask saved. A refused agent now says: ask the IT service desk.');
    await expect(section.locator('.savebar')).toHaveCount(0);
    await expect(section.getByRole('radio', {name: 'A contact you write'})).toBeChecked();
    // The bar that opened the dialog is gone: focus is on the saved choice, never on the page.
    await expect(section.getByRole('radio', {name: 'A contact you write'})).toBeFocused();
    for (const text of [await section.textContent(), await page.getByRole('status').filter({hasText: 'Whom to ask saved.'}).textContent()]) expect(text).not.toContain('desk..');
    expect(consoleErrors).toEqual([]);
  });

  test('Ana reads the saved contact with one period in her banner and in Surfaces in Acme (AC-450)', async ({page, world, consoleErrors}) => {
    await world('surfaces-desk', 'ana');
    await signIn(page, '/my-agents');
    const banner = page.locator('bt-banner').filter({hasText: 'Claude connectors are off for Acme'});
    await expect(banner.locator('.heading')).toHaveText('Claude connectors are off for Acme');
    await expect(banner.locator('.body')).toHaveText('Acme says whom to ask: the IT service desk. Your devices keep working.');
    const foot = page.locator('bt-surfaces');
    await expect(foot.locator('blockquote')).toHaveText('Acme says whom to ask: the IT service desk.');
    await expect(foot.locator('.admins-line')).toHaveCount(0);
    expect(await page.locator('main').textContent()).not.toContain('desk..');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('Ana reads whom to ask on My agents only while a surface is off (AC-448, D571)', async ({page, world, consoleErrors}) => {
    await world('full', 'ana');
    await signIn(page, '/my-agents');
    const foot = page.locator('bt-surfaces');
    await expect(foot.getByRole('heading', {name: 'Surfaces in Acme'})).toBeVisible();
    await expect(foot.locator('.surface-row .surface-name')).toHaveText(['Claude connectors', 'ChatGPT app', 'API and SDK tokens']);
    await expect(foot.locator('.surface-row .chip')).toHaveText(['On', 'Off', 'On']);
    await expect(foot.locator('blockquote')).toHaveText('Ask an admin of Acme; the console lists them.');
    await expect(foot.locator('.admins-line')).toHaveText('Acme’s admins are Lea Park and Omar Haddad.');
    await expect(foot.getByRole('link', {name: 'See them in People'})).toHaveAttribute('href', '/org/people?role=admin');
    await expect(foot.locator('.only-admins')).toHaveCount(0);
    // No control that changes the setting.
    await expect(foot.locator('input, button, .savebar')).toHaveCount(0);
    await expectAccessible(page);
    // Omar switches the ChatGPT app on from a terminal: every surface is on.
    await world('surfaces-on', 'ana');
    await page.reload();
    await expect(page.locator('.agents-by-place')).toBeVisible();
    await expect(page.locator('bt-surfaces')).toHaveCount(0);
    await expect(page.getByText('Surfaces in Acme')).toHaveCount(0);
    expect(consoleErrors).toEqual([]);
  });

  test('says in the dialog what baton refused, and Edit the contact brings Lea back to the field with her reason kept', async ({page, world}) => {
    await world('surfaces-connectors-off', 'lea');
    await signIn(page, '/org/devices');
    const section = page.locator('bt-surfaces');
    await section.getByRole('radio', {name: 'A contact you write'}).check();
    // An unassigned code point: the console leaves it to the server, which refuses it (D609).
    await section.getByRole('textbox', {name: 'Contact'}).fill('the desk \u0378');
    await section.getByRole('button', {name: 'Save whom to ask…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Change whom to ask?'});
    await dialog.getByLabel('Why (shown in Acme’s journal)').fill('Send surface requests to the desk');
    await dialog.getByRole('button', {name: 'Save whom to ask'}).click();
    // The console's own sentence, never the server's detail; Edit the contact sits after the alert, outside it.
    const refused = dialog.locator('.refused');
    await expect(refused.getByRole('alert')).toHaveText(
      'baton did not save it: the contact must be 1 to 200 characters on one line, with no hidden control or direction character. Whom to ask is still The console.',
    );
    // Focus never falls to the page while baton answers: it lands on the refusal's one fix.
    await expect(refused.getByRole('button', {name: 'Edit the contact'})).toBeFocused();
    await refused.getByRole('button', {name: 'Edit the contact'}).click();
    await expect(dialog).toBeHidden();
    await expect(section.getByRole('textbox', {name: 'Contact'})).toBeFocused();
    await section.getByRole('textbox', {name: 'Contact'}).fill('the desk');
    await section.getByRole('button', {name: 'Save whom to ask…'}).click();
    await expect(dialog.getByLabel('Why (shown in Acme’s journal)')).toHaveValue('Send surface requests to the desk');
  });

  test('refuses a hidden character before the dialog, with the reason in words and focus on the field', async ({page, world}) => {
    await world('surfaces-connectors-off', 'lea');
    await signIn(page, '/org/devices');
    const section = page.locator('bt-surfaces');
    await section.getByRole('radio', {name: 'A contact you write'}).check();
    await section.getByRole('textbox', {name: 'Contact'}).fill('the desk\u202e');
    await section.getByRole('button', {name: 'Save whom to ask…'}).click();
    await expect(section.locator('#contact-text-error')).toHaveText('This contact holds a hidden control or direction character, often pasted from a document. Retype it, or paste it as plain text.');
    await expect(section.getByRole('textbox', {name: 'Contact'})).toBeFocused();
    await expect(page.getByRole('dialog', {name: 'Change whom to ask?'})).toBeHidden();
  });

  test('asks for a fresh sign-in before the save when Lea signed in more than 15 minutes ago', async ({page, world}) => {
    await world('old-sign-in', 'lea');
    await signIn(page, '/org/devices');
    const section = page.locator('bt-surfaces');
    await section.getByRole('radio', {name: 'Acme’s admins, by name'}).check();
    await expect(section.locator('.opt.is-chosen .warn-line')).toHaveText('Their names reach the company that runs each refused agent: OpenAI while the ChatGPT app is off.');
    await section.getByRole('button', {name: 'Save whom to ask…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Change whom to ask?'});
    await dialog.getByLabel('Why (shown in Acme’s journal)').fill('Name the admins from now on');
    await dialog.getByRole('button', {name: 'Save whom to ask'}).click();
    await expect(dialog.locator('.step-up')).toContainText('baton asks for this before changes that reach every member’s agent.');
    await expect(dialog.locator('.step-up')).toContainText('Your choice and reason are kept, and you come back here.');
  });

  test('asks before Lea leaves with whom to ask changed, and stays when she says so', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/org/devices');
    const section = page.locator('bt-surfaces');
    await section.getByRole('radio', {name: 'Acme’s admins, by name'}).check();
    await page.locator('a[href="/inbox"]:visible').first().click();
    const leave = page.getByRole('dialog', {name: 'Leave without saving whom to ask?'});
    await expect(leave).toBeVisible();
    await leave.getByRole('button', {name: 'Stay'}).click();
    await expect(page).toHaveURL(/\/org\/devices$/);
    await expect(section.getByRole('radio', {name: 'Acme’s admins, by name'})).toBeChecked();
    await page.locator('a[href="/inbox"]:visible').first().click();
    await leave.getByRole('button', {name: 'Leave'}).click();
    await expect(page).toHaveURL(/\/inbox/);
  });

  test('keeps every part of Whom to ask inside a phone’s width', async ({page, world}) => {
    await world('surfaces-connectors-off', 'lea');
    await signIn(page, '/org/devices');
    const section = page.locator('bt-surfaces');
    await section.getByRole('radio', {name: 'A contact you write'}).check();
    await section.getByRole('textbox', {name: 'Contact'}).fill('the IT service desk, #baton-help in Slack, or the shared mailbox it-desk@acme.example');
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });
});
