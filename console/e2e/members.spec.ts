import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Members', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds the same members.');

  test('removes a member, naming where the work goes', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/org/people');
    // The page opens on its people; an import's placeholder is a row of the list, with Merge… (D511).
    await expect(page.locator('.page-head .context')).toHaveText('8 people in Acme');
    await expect(page.locator('bt-banner')).toHaveCount(0);
    await expect(page.locator('.org-members .row-item').filter({hasText: 'ana@old-mac'})).toContainText('1,204 imported records');
    // Lea's console sign-in and Lea in a terminal on lea-mbp are Lea herself: no device, no agent, not working (D726).
    const lea = page.locator('.org-members .row-item').filter({hasText: 'Lea Park'});
    await expect(lea.locator('[data-label="Devices and agents"]')).toHaveText('2 devices, 2 agents: Claude Code on lea-mbp, Claude Cowork');
    await expect(lea.locator('[data-label="Working now"]')).toHaveText('2 agents');
    const raj = page.locator('.org-members .row-item').filter({hasText: 'Raj Mehta'});
    await expect(raj).toContainText('Away until Jan 6');
    await expect(raj).toContainText('Ledger');
    await expect(page.getByRole('button', {name: 'Invite people'})).toHaveCount(0);
    await expect(page.getByRole('region', {name: 'Invite people'}).locator('bt-command code')).toHaveText(['baton login --admin', 'baton invite add <email>']);
    await expectAccessible(page);
    await page.getByRole('button', {name: 'More for Ana Ruiz'}).click();
    await page.getByRole('button', {name: 'Remove from Acme…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Remove Ana Ruiz from Acme?'});
    await expect(dialog.getByLabel('Who takes Ana’s work')).toHaveValue('mbr_lea');
    await expect(dialog.locator('.consequences')).toContainText('4 live sessions end now, and Ana’s 2 devices and 3 tokens stop working within 5 seconds.');
    await expect(dialog.locator('.consequences')).toContainText(
      'Ana’s claims on src/api/** and docs/refunds.md move to Lea Park’s Claude Code session on lea-mbp with new tokens, and so does the lock on Refunds API. Ana’s pending handoff to Lea Park is accepted with them.',
    );
    await dialog.getByLabel('Why, kept in the organization’s journal').fill('Left Acme on Dec 21');
    await dialog.getByRole('button', {name: 'Remove Ana Ruiz'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Ana Ruiz removed.'})).toHaveText('Ana Ruiz removed. Lea Park holds Ana’s 4 claims.');
    expect(consoleErrors).toEqual([]);
  });

  test('removes a member only after a fresh sign-in, keeping the reason and the successor, and runs it once (AC-186)', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow runs once, on desktop.');
    await world('old-sign-in', 'lea');
    const removals: number[] = [];
    page.on('response', (response) => {
      if (response.request().method() === 'POST' && response.url().includes(':deactivate')) removals.push(response.status());
    });
    await signIn(page, '/org/people');
    await page.getByRole('button', {name: 'More for Ana Ruiz'}).click();
    await page.getByRole('button', {name: 'Remove from Acme…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Remove Ana Ruiz from Acme?'});
    await dialog.getByLabel('Why, kept in the organization’s journal').fill('Left Acme on Dec 20');
    await dialog.getByRole('button', {name: 'Remove Ana Ruiz'}).click();
    const panel = dialog.getByRole('region', {name: 'Sign in again to confirm it is you'});
    await expect(panel).toContainText('Your last sign-in was at 08:10; this needs one from the last 15 minutes.');
    await expect(page.locator('.org-members .row-item').filter({hasText: 'Ana Ruiz'})).toHaveCount(1);
    expect(removals).toEqual([]);
    const popup = page.waitForEvent('popup');
    await panel.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await expect(dialog.getByRole('status')).toContainText('Your reason is kept; check it and remove when ready.');
    await expect(dialog.getByLabel('Why, kept in the organization’s journal')).toHaveValue('Left Acme on Dec 20');
    await expect(dialog.getByLabel('Who takes Ana’s work')).toHaveValue('mbr_lea');
    await dialog.getByRole('button', {name: 'Remove Ana Ruiz'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Ana Ruiz removed.'})).toBeVisible();
    // The console asks for the fresh sign-in before it sends the removal: one call, after it, and it succeeds.
    expect(removals).toEqual([200]);
  });

  test('merges the import placeholder after a fresh sign-in', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The sign-in window flow runs once, on desktop.');
    await world('old-sign-in', 'lea');
    await signIn(page, '/org/people');
    await page.getByRole('button', {name: 'Merge… ana@old-mac'}).first().click();
    const dialog = page.getByRole('dialog', {name: 'Merge ana@old-mac into a member?'});
    await dialog.getByLabel('Member').selectOption({label: 'Ana Ruiz'});
    await expect(dialog.locator('.consequences')).toContainText('1,204 imported records, 312 items, 4 plans, 2,400 lessons and 88 comments are attributed to Ana Ruiz from now on.');
    await expect(dialog.locator('.consequences')).toContainText('This cannot be undone.');
    await dialog.getByLabel('Why, kept in the organization’s journal').fill('ana@old-mac is Ana’s old laptop');
    await dialog.getByRole('button', {name: 'Merge into Ana Ruiz'}).click();
    const popup = page.waitForEvent('popup');
    await dialog.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    await (await popup).waitForEvent('close');
    await dialog.getByRole('button', {name: 'Merge into Ana Ruiz'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Merged.'})).toHaveText('Merged. Ana Ruiz is now named on 1,204 imported records, 312 items and 2,400 lessons.');
    await expect(page.locator('.page-head .context')).toHaveText('8 people in Acme');
    await expect(page.locator('.org-members')).not.toContainText('ana@old-mac');
  });

  test('lists a member’s own team read-only for someone who is not an admin, with no action column', async ({page, world, consoleErrors}) => {
    await world('full', 'ben');
    await signIn(page, '/org/people');
    // Ben is in the Payments team only: People shows its four people, never Cara's Ledger team (console.md, People).
    await expect(page.locator('.page-head .context')).toHaveText('4 of Acme’s 8 people: your team, Payments. Admins see everyone.');
    await expect(page.locator('.org-members .row-item').filter({hasText: 'Cara Lind'})).toHaveCount(0);
    await expect(page.locator('.org-members .row-item')).toHaveCount(4);
    const ben = page.locator('.org-members .row-item').filter({hasText: 'Ben Okafor'});
    await expect(ben).toContainText('(you)');
    // Ben is given only his own devices and agents (D703): his row counts them, anyone else's two cells stay empty.
    await expect(ben.locator('[data-label="Devices and agents"]')).not.toBeEmpty();
    const ana = page.locator('.org-members .row-item').filter({hasText: 'Ana Ruiz'});
    await expect(ana.locator('[data-label="Devices and agents"]')).toHaveText('');
    await expect(ana.locator('[data-label="Working now"]')).toHaveText('');
    expect(consoleErrors).toEqual([]);
    await expect(page.getByRole('button', {name: /^More for/})).toHaveCount(0);
    await expect(page.getByRole('button', {name: 'Invite people'})).toHaveCount(0);
    await expect(page.getByText('ana@old-mac')).toHaveCount(0);
  });

  test('gives a member who is not an admin only their own agents and devices, and refuses another member’s, as the server does', async ({page, world}) => {
    await world('full', 'ana');
    await signIn(page, '/org/people');
    const agents = await page.request.get('/v1/agents?limit=500');
    expect(agents.status()).toBe(200);
    const owners = ((await agents.json()) as {items: {member: {id: string}}[]}).items.map((agent) => agent.member.id);
    expect(new Set(owners)).toEqual(new Set(['mbr_ana']));
    for (const read of ['/v1/agents?member=mbr_lea', '/v1/devices?member=mbr_lea']) {
      const refused = await page.request.get(read);
      expect(refused.status(), read).toBe(403);
    }
  });

  test('refuses member=me on listDevices and listAgents with the server’s 422, to an admin and a member alike (D702)', async ({page, world}) => {
    for (const reader of ['lea', 'ana'] as const) {
      await world('full', reader);
      await signIn(page, '/org/people');
      for (const read of ['/v1/devices?member=me', '/v1/agents?member=me']) {
        const refused = await page.request.get(read);
        expect(refused.status(), `${reader}: ${read}`).toBe(422);
        expect(await refused.json(), `${reader}: ${read}`).toMatchObject({
          type: 'https://baton.firefly.dev/problems/validation',
          title: 'Validation failed',
          detail: 'member is not a mbr_ id.',
          errors: [{pointer: '/query/member', message: 'not a mbr_ id'}],
        });
      }
    }
  });
});
