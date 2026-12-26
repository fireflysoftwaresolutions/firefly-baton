import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('My agents, and the organization’s Agents and devices', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same devices.');

  test('lists each agent under where it runs, and revokes a computer no agent has run on, which counts none (AC-433)', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/my-agents');
    const context = page.locator('.page-head .context');
    // Claude Cowork has live sessions in EU fee launch and Payments, and is one agent; lea-studio holds none. Lea's
    // console sign-in and Lea in a terminal on lea-mbp are Lea herself: no group, no row and no count (D726).
    await expect(context).toHaveText('2 agents act for you: 1 in your chats and 1 on your computer; 2 are working now');
    await expect(page.locator('.agents-by-place .group-head')).toHaveText(['In your chats · signed in through Claude', 'lea-mbp · macOS 15', 'lea-studio · macOS 15']);
    // A chat agent runs in your chats, by its own label, never as a connector (D284).
    await expect(page.getByRole('list', {name: 'In your chats'}).getByRole('listitem')).toContainText(['Claude Cowork']);
    await expect(page.getByRole('list', {name: 'lea-mbp · macOS 15'}).getByRole('listitem')).toContainText(['Claude Code']);
    await expect(page.getByRole('list', {name: 'lea-studio · macOS 15'}).getByRole('listitem')).toContainText('No agent has run here. Your own baton commands ran here last on Dec 18.');
    await expect(page.locator('.page-head .page-actions .btn')).toHaveText(['Connect in your chats', 'Connect on a computer']);
    await expectAccessible(page);
    if (isMobile) {
      // On a phone Manage starts at the row's edge, with the labels of the lines above it.
      const row = page.getByRole('list', {name: 'lea-mbp · macOS 15'}).getByRole('listitem').first();
      const label = await row.locator('[data-label="Can do"]').evaluate((cell) => cell.getBoundingClientRect().left);
      const manage = await row.getByRole('button', {name: /^Manage/}).evaluate((button) => {
        const range = document.createRange();
        range.selectNodeContents(button);
        return range.getBoundingClientRect().left;
      });
      expect(Math.abs(manage - label)).toBeLessThanOrEqual(1);
    }
    await page.getByRole('button', {name: 'Manage lea-studio'}).click();
    const sheet = page.getByRole('dialog', {name: 'lea-studio'});
    await sheet.getByRole('button', {name: 'Revoke this device…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Revoke lea-studio?'});
    await expect(dialog.locator('.consequences')).toContainText('No session runs on it now, so no claim is released.');
    await dialog.getByLabel('I no longer use it').check();
    // The note is required, and its label says so before the reader types; an example sits under it, never inside.
    const note = dialog.getByLabel('Reason (at least 10 characters, kept in the journal)');
    await expect(note).toHaveAccessibleDescription(/^For example: Sold it in December 10 more characters$/);
    await expect(note).not.toHaveAttribute('placeholder');
    await expect(dialog.getByRole('button', {name: 'Revoke lea-studio'})).toBeDisabled();
    await note.fill('Sold the studio machine');
    await dialog.getByRole('button', {name: 'Revoke lea-studio'}).click();
    await expect(page.getByRole('status').filter({hasText: 'lea-studio revoked.'})).toHaveText('lea-studio revoked. Its tokens stop working within 5 seconds.');
    await expect(page.locator('.agents-by-place .group-head')).toHaveText(['In your chats · signed in through Claude', 'lea-mbp · macOS 15']);
    await expect(context).toHaveText('2 agents act for you: 1 in your chats and 1 on your computer; 2 are working now');
  });

  // AC-354: All projects lists Live and History, History opens on the results newest first, and My agents offers two equal ways to connect
  test('an auditor with no agent finds Live and History in All projects, and two equal ways to connect in My agents', async ({page, world, isMobile, consoleErrors}) => {
    await world('full', 'ida');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    await page.getByRole('button', {name: /^EU fee launch.*change project$/}).filter({visible: true}).click();
    await page.getByRole('dialog', {name: 'Change where you work'}).filter({visible: true}).getByRole('link', {name: /^All projects/}).click();
    await expect(page).toHaveURL(/\/live$/);
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    const place = page.locator('section.place').filter({visible: true});
    await expect(place.locator('.nav-list a .nav-label')).toHaveText(['Live', 'History']);
    await place.getByRole('link', {name: 'History'}).click();
    await expect(page).toHaveURL(/\/history$/);
    await expect(page.locator('.page-head .context')).toHaveText(/ results across Acme in the last 14 days$/);
    const times = await page.locator('main .row-item .cell.end').allTextContents();
    expect(times.length).toBeGreaterThan(2);
    expect([...times].sort().reverse()).toEqual(times);

    await page.goto('/my-agents');
    await expect(page.locator('.page-head .context')).toHaveText('No agent acts for you yet');
    const choices = page.locator('.page-head .page-actions .btn');
    await expect(choices).toHaveText(['Connect in your chats', 'Connect on a computer']);
    // Two equal choices: neither is the primary, and both draw the same.
    await expect(page.locator('main .btn.primary')).toHaveCount(0);
    const looks = await choices.evaluateAll((buttons) => buttons.map((button) => getComputedStyle(button).backgroundColor));
    expect(looks[0]).toBe(looks[1]);
    await page.getByRole('button', {name: 'Connect on a computer'}).click();
    const sheet = page.getByRole('dialog', {name: 'Connect an agent'});
    await expect(sheet.getByRole('radio', {name: /^On a computer/})).toBeChecked();
    await expect(sheet.locator('bt-command code')).toHaveText(/^baton login --url /);
    await expect(sheet).toContainText('Open the link it prints, check that the code matches, and approve the computer.');
    await sheet.getByRole('radio', {name: /^In your chats/}).check();
    await expect(sheet).toContainText('Open Customize, then Connectors, then Add custom connector.');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('opens, from an agent in the chats, the connector it runs on when the reader has two', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, '/my-agents');
    const chats = page.getByRole('list', {name: /^In your chats/});
    await expect(chats.getByRole('listitem')).toContainText(['Claude Cowork', 'ChatGPT']);
    // ChatGPT runs on Ben's ChatGPT connector, the second of the two: its Manage opens that one.
    await chats.getByRole('listitem').filter({hasText: 'ChatGPT'}).getByRole('button', {name: /^Manage/}).click();
    await expect(page.getByRole('dialog', {name: 'ChatGPT'})).toBeVisible();
  });

  test('lists the agents of a reader who revoked every computer and connector under Place not known yet (D616)', async ({page, world}) => {
    await world('devices-revoked', 'lea');
    await signIn(page, '/my-agents');
    // baton still lists the agents that ran on the revoked devices: the page counts them and lists them, never none.
    await expect(page.locator('.page-head .context')).toHaveText('2 agents act for you: 2 with no known place; none is working now');
    await expect(page.locator('.agents-by-place .group-head')).toHaveText(['Place not known yet']);
    await expect(page.getByRole('list', {name: 'Place not known yet'}).getByRole('listitem')).toContainText(['Claude Cowork', 'Claude Code']);
    await expect(page.getByRole('heading', {name: 'No agent acts for you yet'})).toHaveCount(0);
    await expect(page.locator('.page-head .page-actions .btn')).toHaveText(['Connect in your chats', 'Connect on a computer']);
    await expectAccessible(page);
  });

  test('keeps the last Copy of Connect in your chats clear of the sheet’s footer when Tab reaches it (WCAG 2.4.11)', async ({page, world, consoleErrors}) => {
    await world('empty', 'ana');
    await signIn(page, '/my-agents');
    await page.locator('.page-head').getByRole('button', {name: 'Connect in your chats'}).click();
    const sheet = page.getByRole('dialog', {name: 'Connect an agent'});
    await expect(sheet).toContainText('Connect Claude in your chats');
    await page.waitForFunction(() => document.getAnimations().every((animation) => animation.playState !== 'running'));
    const copies = sheet.locator('.sheet-body').getByRole('button', {name: /^Copy/});
    // From the Copy before it, which is in view and so is not scrolled to, as a keyboard reader goes down the steps.
    await copies.nth(-2).focus();
    await page.keyboard.press('Tab');
    await expect(copies.last()).toBeFocused();
    const [last, foot] = await Promise.all([copies.last().boundingBox(), sheet.locator('.sheet-foot:not(.off)').boundingBox()]);
    expect(last!.y + last!.height).toBeLessThanOrEqual(foot!.y);
    expect(consoleErrors).toEqual([]);
  });

  test('makes a connector token, shows it once, and clears it', async ({page, world}) => {
    await world('empty', 'ana');
    await signIn(page, '/my-agents');
    await expect(page.locator('.page-head .context')).toHaveText('No agent acts for you yet');
    await expect(page.getByRole('heading', {name: 'Work with your team from Claude'})).toBeVisible();
    await expect(page.getByRole('heading', {name: 'No agent acts for you yet'})).toHaveCount(0);
    await page.locator('.empty').getByRole('button', {name: 'See the steps'}).click();
    const sheet = page.getByRole('dialog', {name: 'Connect an agent'});
    await expect(sheet).toContainText('Open Customize, then Connectors, then Add custom connector.');
    await expect(sheet).toContainText('On Claude’s Free plan you can add one custom connector.');
    await sheet.getByRole('button', {name: 'Use a token instead'}).click();
    const form = sheet.getByRole('form', {name: 'Make a connector token'});
    await expect(form.getByLabel('See the board, work items and plans')).toBeChecked();
    await expect(form.getByLabel('Start and change work items')).not.toBeChecked();
    await form.getByRole('button', {name: 'Make the token'}).click();
    const secret = sheet.getByRole('region', {name: 'Copy it now: baton shows it once'});
    await expect(secret).toContainText('btn_con_');
    await expect(sheet).toContainText('Add a request header named Authorization, with what you copied as its value.');
    await sheet.getByRole('button', {name: 'I copied it'}).click();
    await expect(page.getByText('btn_con_')).toHaveCount(0);
  });

  test('an admin revokes another member’s device after a fresh sign-in, naming the owner and the claims', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/org/devices');
    await expect(page.locator('.page-head .context')).toHaveText(/^\d+ devices and connectors in Acme, \d+ with live sessions$/);
    await page.getByRole('button', {name: 'Revoke… ana-mbp'}).click();
    const dialog = page.getByRole('dialog', {name: 'Revoke Ana Ruiz’s ana-mbp?'});
    await expect(dialog.locator('.consequences')).toContainText('Its 3 live sessions end. src/api/** and docs/refunds.md stay in Ana’s handoff to you.');
    await expect(dialog.locator('.consequences')).toContainText('Ana is told in the inbox, with your reason.');
    await dialog.getByLabel('Why, shown to Ana and kept in the journal').fill('Reported stolen with her bag on Dec 20');
    await dialog.getByRole('button', {name: 'Revoke ana-mbp'}).click();
    const popup = page.waitForEvent('popup');
    await dialog.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await expect(dialog.getByRole('status')).toContainText('Your reason is kept; check it and revoke when ready.');
    await dialog.getByRole('button', {name: 'Revoke ana-mbp'}).click();
    await expect(page.getByRole('status').filter({hasText: 'ana-mbp revoked.'})).toHaveText('ana-mbp revoked. Its tokens stop working within 5 seconds; Ana is told.');
  });
});
