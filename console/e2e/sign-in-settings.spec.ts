// Organization › Sign-in, the link page and the sign-in page's routing (ADR 0049, ADR 0051), on the fixture world.
// Each flow is tagged @sso with the acceptance criteria it drives, so the end-to-end scenarios against the real
// server (e2e/org_sign_in, the QA engineer's) can follow the same steps through the console.
import {ANA_LINK, LEA_LINK} from './fixtures/worlds/sign-in.ts';
import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Organization sign-in @sso', () => {
  test.skip(realServer, 'Runs on the fixture world until the server seeds Acme’s provider (sso-build).');

  test('an admin adds Entra ID, tests it in a window and turns it on (AC-373, AC-374)', async ({page, context, world, consoleErrors}) => {
    await world('sso-none', 'lea');
    await signIn(page, '/org/sign-in');
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Sign-in');
    await expect(page.getByText('Acme ID signs in everyone at Acme')).toBeVisible();
    await expectAccessible(page);
    await page.getByRole('button', {name: 'Add a provider'}).click();
    await page.getByLabel('Directory (tenant) id').fill('0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f');
    await page.getByLabel('Application (client) id').fill('8c1e2f40-7d3b-4a5e-9f60-1b2c3d4e5f60');
    await page.getByLabel('Client secret', {exact: true}).fill(['fixture', 'only', 'secret'].join('-'));
    await page.getByRole('button', {name: 'Add the provider'}).click();
    const dialog = page.getByRole('dialog', {name: 'Add Acme Entra ID?'});
    await dialog.getByLabel('Why').fill('Acme signs in with Entra ID from January');
    const created = page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith('/v1/organization/identity-providers'));
    await dialog.getByRole('button', {name: 'Add the provider'}).click();
    expect((await created).postDataJSON()).toMatchObject({kind: 'entra_id', tenant_id: '0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f', groups_from: 'groups'});
    await expect(page.getByRole('heading', {name: 'Acme Entra ID'})).toBeVisible();
    await expect(page.locator('.card .facts')).toContainText('Ends in cret; no end date given');

    // Test sign-in opens the provider in a window; the window lands on /org/sign-in/tested and tells this tab.
    const popup = context.waitForEvent('page');
    await page.getByRole('button', {name: 'Test sign-in'}).first().click();
    const window = await popup;
    await window.waitForURL((url) => url.pathname === '/org/sign-in/tested');
    await expect(page.getByRole('heading', {name: 'Test sign-in'})).toBeVisible();
    // The test card's own chip, in its header: its steps carry chips too while the test still waits for the sign-in.
    await expect(page.locator('.test-card > header bt-state-chip')).toHaveText('Passed');
    await expect(page.getByText('The test signed nobody in and linked nobody.')).toBeVisible();
    await expect(page.getByText('Signs in as Lea Park, the member this account is linked to.')).toBeVisible();

    await page.getByRole('button', {name: 'Turn on Acme Entra ID'}).click();
    const turnOn = page.getByRole('dialog', {name: 'Turn on Acme Entra ID?'});
    await turnOn.getByLabel('Why').fill('The test passed for Lea; Acme moves to Entra ID');
    await turnOn.getByRole('button', {name: 'Turn on Acme Entra ID'}).click();
    await expect(page.getByText('Acme Entra ID signs in Acme’s people; Acme ID still works')).toBeVisible();
    await expect(page.locator('section.card bt-state-chip').first()).toHaveText('On');
    expect(consoleErrors).toEqual([]);
  });

  test('a verified domain shows its TXT record, and Verify says when the record is not there yet (AC-377)', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/org/sign-in');
    const pending = page.locator('.domain', {hasText: 'acme-research.example'});
    await expect(pending.getByText('Waiting for the record')).toBeVisible();
    await expect(pending.locator('.record code').first()).toHaveText('_baton-challenge.acme-research.example');
    await pending.getByRole('button', {name: 'Verify acme-research.example'}).click();
    await expect(pending.getByRole('alert')).toHaveText('baton found no TXT record at _baton-challenge.acme-research.example yet. DNS changes can take an hour to show; try again later.');
  });

  test('a shorter suspension window says whom it stops before Save is offered (AC-398, D347)', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/org/sign-in');
    const field = page.getByLabel(/Days without a sign-in through Acme Entra ID/);
    await field.fill('3');
    await expect(page.locator('#sp-window-line')).toHaveText(
      'A 3-day window stops 5 members’ agents and devices at once: Ana Ruiz, Ben Okafor, Cara Lind, Raj Mehta and Tom Nguyen. 2 more members get the 2-day notice.',
    );
    await page.getByRole('button', {name: 'Save the sign-in rules'}).click();
    const dialog = page.getByRole('dialog', {name: 'Save the sign-in rules?'});
    await dialog.getByLabel('Why').fill('A shorter window after the access review');
    const saved = page.waitForRequest((request) => request.method() === 'PUT' && request.url().endsWith('/v1/organization/sign-in/policy'));
    await dialog.getByRole('button', {name: 'Save the sign-in rules'}).click();
    expect((await saved).postDataJSON()).toMatchObject({required: false, suspend_after_days: 3});
  });

  test('a member follows their link: the old sign-in first, then Acme Entra ID (AC-376, R61.9)', async ({page, world}) => {
    await world('full', 'ana');
    // The address an admin copies names the link's organization, and the old-way sign-in keeps it.
    await page.goto(`/link/${ANA_LINK}?org=acme`);
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Move your sign-in');
    const login = page.waitForRequest((request) => new URL(request.url()).pathname === '/auth/login');
    await page.getByRole('button', {name: 'Sign in with Acme ID'}).click();
    expect(new URL((await login).url()).searchParams.get('organization')).toBe('acme');
    await page.waitForURL((url) => url.pathname === `/link/${ANA_LINK}`);
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Sign in with Acme Entra ID');
    await expectAccessible(page);
    await page.getByRole('button', {name: 'Sign in with Acme Entra ID'}).click();
    await page.waitForURL((url) => url.pathname === '/inbox');
  });

  test('a link of another member says so, and offers to sign out', async ({page, world}) => {
    await world('full', 'ben');
    await signIn(page, `/link/${LEA_LINK}`);
    await expect(page.getByRole('heading', {level: 1})).toHaveText('This link is not for you');
    await expect(page.getByRole('button', {name: 'Sign out'})).toBeVisible();
  });

  test('the sign-in page asks for the work email and routes by it, or names the provider of ?org= (AC-378, R61.6)', async ({page, world}) => {
    await world('full', 'lea');
    await page.goto('/sign-in');
    await page.getByLabel('Work email').fill('omar@acme.example');
    const login = page.waitForRequest((request) => new URL(request.url()).pathname === '/auth/login');
    await page.getByRole('button', {name: 'Continue'}).click();
    expect(new URL((await login).url()).searchParams.get('login_hint')).toBe('omar@acme.example');
    await page.goto('/sign-in?org=acme');
    await expect(page.getByRole('button', {name: 'Sign in with Acme Entra ID'})).toBeVisible();
    await expect(page.getByLabel('Work email')).toHaveCount(0);
    await page.goto('/sign-in?problem=provider-required&org=acme');
    await expect(page.getByRole('alert')).toContainText('Acme signs in through Acme Entra ID');
    // A break-glass admin signs in through the deployment's provider with the organization named.
    const breakGlass = page.waitForRequest((request) => new URL(request.url()).pathname === '/auth/login');
    await page.getByRole('button', {name: 'Sign in with Acme ID instead'}).click();
    const asked = new URL((await breakGlass).url()).searchParams;
    expect([asked.get('provider'), asked.get('organization')]).toEqual(['deployment', 'acme']);
  });
});
