import {expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Work board, teams and choosing an organization', () => {
  test.skip(realServer, 'These flows run on the fixture world until the server seeds the same moment.');

  test('shows what is open, who has it and what is in the way, by person', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    await expect(page.getByRole('heading', {level: 1, name: 'Work'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('11 open items and 2 done in EU fee launch; 2 have nobody on them');
    await expect(page.locator('.wb-head h3')).toHaveText(['Ready', 'In progress', 'Blocked', 'In review', 'Done']);
    await expect(page.locator('.wip').nth(1)).toHaveClass(/over/);
    await expect(page.locator('.wip').nth(1)).toContainText('of a limit of 3');
    await expect(page.locator('.wb-head').nth(1).locator('.lane-limit')).toHaveText('At most 2 cards per lane');
    await expect(page.locator('.toolbar-note')).toContainText('Backlog and Canceled are hidden: 1 item in the backlog.');
    await expect(page.locator('.wb-lane-head').first()).toContainText('Nobody yet');
    await expect(page.locator('.wb-lane-head').filter({hasText: 'Raj Mehta'})).toContainText('away until Jan 6');
    await expect(page.locator('.wcard').filter({hasText: 'Source review for FR fees'})).toContainText('Ana asks to take');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('keeps every card’s footer inside its card, its due line wrapping rather than running out', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    await expect(page.locator('.wcard').first()).toBeVisible();
    const outside = await page.locator('.wcard').evaluateAll((cards) =>
      cards.flatMap((card) => {
        const edge = card.getBoundingClientRect().right;
        return [...card.querySelectorAll('footer *')].filter((part) => part.getBoundingClientRect().right > edge + 0.5).map((part) => `${card.querySelector('.wtitle')?.textContent?.trim()}: ${part.textContent?.trim()}`);
      }),
    );
    expect(outside).toEqual([]);
  });

  test('keeps the column heads in view while the board scrolls, where every column fits', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'A phone shows one column at a time, each cell naming its column.');
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    const heads = page.locator('.wb-heads');
    await expect(heads.locator('h3')).toHaveText(['Ready', 'In progress', 'Blocked', 'In review', 'Done']);
    expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBeGreaterThan(page.viewportSize()!.height + 200);
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(200);
    // The heads sit right under the page header, over the lanes scrolling beneath them.
    const header = (await page.locator('header.top').boundingBox())!;
    const box = (await heads.boundingBox())!;
    expect(Math.abs(box.y - (header.y + header.height))).toBeLessThanOrEqual(1);
    // With a card's sheet beside it the columns no longer fit: the board scrolls sideways again, nothing cut off.
    await page.locator('.wcard .wlink').first().click();
    await expect(page.locator('dialog.sheet')).toBeVisible();
    const board = page.locator('.wb');
    await expect.poll(() => board.evaluate((element) => getComputedStyle(element).overflowX)).toBe('auto');
    expect(await board.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(true);
  });

  test('colors a phone’s browser bar as the page: its paper in light, its charcoal in dark', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    // The theme color the browser picks for the scheme, beside the page's own canvas.
    const bar = () =>
      page.evaluate(() => ({
        picked: [...document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')].filter((meta) => !meta.media || matchMedia(meta.media).matches).map((meta) => meta.content),
        canvas: getComputedStyle(document.documentElement).getPropertyValue('--canvas').trim(),
      }));
    await page.emulateMedia({colorScheme: 'light'});
    expect(await bar()).toEqual({picked: ['#f3f1eb'], canvas: '#f3f1eb'});
    await page.emulateMedia({colorScheme: 'dark'});
    expect(await bar()).toEqual({picked: ['#10110f'], canvas: '#10110f'});
  });

  test('names the column in each cell on a phone, and keeps the lane’s name in view as it scrolls sideways', async ({page, world, isMobile}) => {
    test.skip(!isMobile, 'A desktop shows the column heads above every lane.');
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    const lane = page.locator('.wb-lane').first();
    const cells = lane.locator('.wb-col');
    await expect(cells).toHaveCount(5);
    const names = await cells.evaluateAll((all) => all.map((cell) => getComputedStyle(cell, '::before').content));
    // Shown, with no alternative text: the cell's group label already says the column to a screen reader.
    expect(names).toEqual(['"Ready" / ""', '"In progress" / ""', '"Blocked" / ""', '"In review" / ""', '"Done" / ""']);
    // Scrolled to the last column, the lane still says whose it is.
    await page.locator('.wb').evaluate((board) => board.scrollTo({left: board.scrollWidth}));
    await expect.poll(() => page.locator('.wb').evaluate((board) => board.scrollLeft)).toBeGreaterThan(0);
    await expect(lane.locator('.wb-lane-head')).toBeInViewport({ratio: 1});
  });

  test('keeps a scroll over the card’s sheet inside the sheet', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'A phone’s sheet covers the board; nothing scrolls behind it.');
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    await page.locator('.wcard .wlink').first().click();
    const sheet = page.locator('dialog.sheet');
    await expect(sheet.getByRole('link', {name: 'Open the item'})).toBeVisible();
    // A wheel over the sheet beside the board scrolls the sheet, never the board behind it.
    const before = await page.evaluate(() => window.scrollY);
    const box = (await sheet.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, 600);
    await page.waitForFunction(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)))));
    expect(await page.evaluate(() => window.scrollY)).toBe(before);
  });

  // AC-352: the place block is the only scope control, and Give to… takes 2 actions
  test('changes the project from In use to the same view of Payments, and gives a card to Cara in two actions from Work', async ({page, world, isMobile, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live/in-use?find=Ana');
    const placeMenu = async (current: string) => {
      if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
      await page.getByRole('button', {name: /change project$/}).filter({hasText: current}).filter({visible: true}).click();
      return page.getByRole('dialog', {name: 'Change where you work'}).filter({visible: true});
    };
    // Nothing in the page itself changes the project: the place block does.
    await expect(page.getByRole('main').getByRole('button', {name: /change project/})).toHaveCount(0);
    await (await placeMenu('EU fee launch')).getByRole('button', {name: /^Payments Payments team/}).click();
    await expect(page).toHaveURL(/\/projects\/acme\/payments\/live\/in-use$/);
    await expect(page.getByRole('navigation', {name: 'Views of now'}).getByRole('link', {name: /^In use/})).toHaveAttribute('aria-current', 'page');
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    await expect(page.locator('section.place .place-switch .name').filter({visible: true})).toHaveText('Payments');
    if (isMobile) await page.keyboard.press('Escape');

    await (await placeMenu('Payments')).getByRole('button', {name: /^EU fee launch Payments team/}).click();
    await expect(page).toHaveURL(/\/projects\/acme\/eu-fee-launch\/live\/in-use$/);
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    await page.locator('section.place').filter({visible: true}).getByRole('link', {name: 'Work'}).click();
    await expect(page).toHaveURL(/\/projects\/acme\/eu-fee-launch\/work/);
    const card = page.getByRole('article', {name: 'Interview two DE acquirers'});
    const moved = page.waitForRequest((request) => request.url().includes(':move') && request.method() === 'POST');
    // Action 1: Give to… on the card.
    await card.getByRole('button', {name: 'Give Interview two DE acquirers to…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Give Interview two DE acquirers to…'});
    await dialog.getByRole('radio', {name: /^Cara Lind,/}).check();
    await dialog.getByRole('textbox', {name: /^Why, shown to/}).fill('Cara screens the DE sources');
    // Action 2: Give it to Cara.
    await dialog.getByRole('button', {name: 'Give it to Cara'}).click();
    expect((await moved).postDataJSON()).toMatchObject({responsible: {member: 'mbr_cara'}, assignment_reason: 'Cara screens the DE sources'});
    await expect(page.getByRole('status').filter({hasText: 'Given to Cara Lind.'})).toHaveText('Given to Cara Lind. Ana is told.');
    await expect(card.locator('xpath=ancestor::*[contains(@class,"wb-col")]')).toHaveAttribute('aria-label', 'Ready, Cara Lind');
    expect(consoleErrors).toEqual([]);
  });

  test('moves a card with the keyboard and confirms it with Undo', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    const card = page.getByRole('article', {name: 'Interview two DE acquirers'});
    await card.focus();
    await page.keyboard.press('Space');
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('Space');
    await expect(page.getByRole('status').filter({hasText: 'Moved “Interview two DE acquirers”'})).toContainText('In progress is over its limit of 3.');
    await expect(card.locator('xpath=ancestor::*[contains(@class,"wb-col")]')).toHaveAttribute('aria-label', 'In progress, Ana Ruiz');
    await page.getByRole('button', {name: 'Undo'}).click();
    await expect(card.locator('xpath=ancestor::*[contains(@class,"wb-col")]')).toHaveAttribute('aria-label', 'Ready, Ana Ruiz');
  });

  test('refuses to give work someone is doing to another person, and says why in the card', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    const card = page.getByRole('article', {name: 'EU fee benchmarks'});
    // Give to… on the card: always shown, never only on hover.
    await card.getByRole('button', {name: 'Give EU fee benchmarks to…'}).click();
    const dialog = page.getByRole('dialog', {name: 'Give EU fee benchmarks to…'});
    await dialog.getByRole('radio', {name: /^Ben Okafor,/}).check();
    await dialog.getByLabel('Why, shown to Ana and Ben').fill('Ana is out until Thursday; Ben has the numbers.');
    await dialog.getByRole('button', {name: 'Give it to Ben'}).click();
    await expect(card.locator('.refused [role=alert]')).toHaveText('Ana Ruiz is working on it: ask for a handoff instead.');
    // A keyboard user keeps their place: focus is back on the card's Give to…, beside the refusal.
    await expect(card.getByRole('button', {name: 'Give EU fee benchmarks to…'})).toBeFocused();
    await expect(card.locator('.refused').getByRole('button', {name: 'Copy details'})).toHaveCount(0);
    await expect(card.locator('xpath=ancestor::*[contains(@class,"wb-col")]')).toHaveAttribute('aria-label', 'In progress, Ana Ruiz');
  });

  test('adds a work item from the board with its template’s parts, and shows its card on the lane', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    await page.getByRole('button', {name: 'Add work item'}).click();
    const dialog = page.getByRole('dialog', {name: 'Add work item to EU fee launch'});
    await expect(dialog.getByLabel('Kind of work')).toHaveValue('research');
    await expect(dialog.getByText('Answer a question from sources, with findings that cite them. Done when')).toBeVisible();
    await expect(dialog.getByText('More from the research template: Scope, Sources to use, Due')).toBeVisible();
    await expect(dialog.getByLabel('Plan')).toHaveValue('P-ii8w0plan01');
    await expect(dialog.getByRole('button', {name: 'Add work item'})).toBeDisabled();
    await dialog.getByLabel('Title').fill('IT fees');
    await dialog.getByLabel('Question').fill('What do card fees cost small merchants in Italy, from the 2026 price lists?');
    await dialog.getByRole('button', {name: /^Nobody yet/}).click();
    await page.getByRole('dialog', {name: 'Who does it'}).getByRole('button', {name: /^Ana Ruiz Research/}).click();
    await expect(dialog.getByText('Ana Ruiz is told and finds it in their inbox and on their lane.')).toBeVisible();
    await expectAccessible(page);
    await dialog.getByRole('button', {name: 'Add work item'}).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole('status').filter({hasText: 'Added IT fees to Ready, for Ana Ruiz.'})).toBeVisible();
    const card = page.getByRole('article', {name: 'IT fees'});
    await expect(card).toBeFocused();
    await expect(card.locator('xpath=ancestor::*[contains(@class,"wb-col")]')).toHaveAttribute('aria-label', 'Ready, Ana Ruiz');
    await expect(page.locator('.page-head .context')).toHaveText('12 open items and 2 done in EU fee launch; 2 have nobody on them');
    expect(consoleErrors).toEqual([]);
  });

  test('asks before discarding a work item that has something typed', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    await page.getByRole('button', {name: 'Add work item'}).click();
    const dialog = page.getByRole('dialog', {name: 'Add work item to EU fee launch'});
    await dialog.getByLabel('Title').fill('IT fees');
    await page.keyboard.press('Escape');
    await expect(dialog.getByText('Discard this work item?')).toBeVisible();
    await expect(dialog.getByRole('button', {name: 'Keep writing'})).toBeFocused();
    await dialog.getByRole('button', {name: 'Discard'}).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole('article', {name: 'IT fees'})).toHaveCount(0);
  });

  test('remembers the columns a person shows on this board, and keeps them in the address', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    await page.getByRole('button', {name: /Group: Person/}).click();
    await page.getByRole('dialog', {name: 'Show the board'}).getByLabel('Backlog').check();
    await expect(page).toHaveURL(/columns=backlog,ready,in_progress,blocked,in_review,done$/);
    await expect(page.locator('.wb-head h3')).toHaveText(['Backlog', 'Ready', 'In progress', 'Blocked', 'In review', 'Done']);
    await page.goto('/projects/acme/eu-fee-launch/work');
    await expect(page).toHaveURL(/columns=backlog,ready,in_progress,blocked,in_review,done$/);
    await expect(page.locator('.wb-head h3').first()).toHaveText('Backlog');
  });

  test('leads an empty board with Add work item and Start from a plan', async ({page, world}) => {
    await world('empty', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    const empty = page.getByRole('region', {name: 'Add the first piece of work'});
    await expect(empty.getByRole('button', {name: 'Add work item'})).toBeVisible();
    await expect(empty.getByRole('link', {name: 'Start from a plan'})).toHaveAttribute('href', '/projects/acme/eu-fee-launch/work/plans');
    await expect(empty.locator('code')).toHaveText('baton import devkit <path>');
    await expectAccessible(page);
  });

  test('lists a team’s people with their agents and room', async ({page, world}) => {
    await page.emulateMedia({reducedMotion: 'reduce'});
    await world('full', 'lea');
    await signIn(page, '/org/teams');
    await page.getByRole('link', {name: 'Payments'}).click();
    await expect(page.getByRole('heading', {level: 1, name: 'Payments team'})).toBeVisible();
    await expect(page.locator('.page-head .context')).toHaveText('Led by Lea Park; 4 people and 9 agents in its 3 projects');
    await page.getByRole('button', {name: 'Ana Ruiz'}).click();
    const sheet = page.getByRole('dialog', {name: 'Ana Ruiz'});
    await expect(sheet).toContainText('Claude Code');
    await expectAccessible(page);
  });

  test('a team’s lead makes a new project for the team, with no repository, and lands on its overview', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/org/teams/team_payments');
    const projects = page.getByRole('region', {name: 'Projects'});
    await projects.getByRole('button', {name: 'New project'}).click();
    const dialog = page.getByRole('dialog', {name: 'New project for the Payments team'});
    await expect(dialog.getByRole('button', {name: 'Create project'})).toBeDisabled();
    await dialog.getByLabel('Name').fill('Fee pricing study 2026');
    await expect(dialog.getByLabel('Key')).toHaveValue('acme/fee-pricing-study-2026');
    await expect(dialog.getByLabel('Time zone')).toHaveValue('Europe/Madrid');
    await expect(dialog.getByRole('radio', {name: /^Everyone in Acme/})).toBeChecked();
    await expect(dialog.getByText(/remote|branch/i)).toHaveCount(0);
    await expectAccessible(page);
    const created = page.waitForRequest((request) => request.url().endsWith('/v1/projects') && request.method() === 'POST');
    await dialog.getByRole('button', {name: 'Create project'}).click();
    const body = (await created).postDataJSON() as Record<string, unknown>;
    expect(Object.keys(body).sort()).toEqual(['default_item_type', 'key', 'name', 'open_to_take_default', 'team', 'time_zone', 'visibility']);
    await expect(page).toHaveURL(/\/projects\/acme\/fee-pricing-study-2026$/);
    await expect(page.getByRole('status').filter({hasText: 'Created'})).toHaveText('Created Fee pricing study 2026. Add its sources next, on its Sources page.');
    await expect(page.getByRole('heading', {level: 1})).toContainText('Fee pricing study 2026');
    expect(consoleErrors).toEqual([]);
  });

  test('the empty board of a new organization offers New project to an admin, who picks the team', async ({page, world}) => {
    await world('new-org', 'lea');
    // A new organization has no project yet, so it starts in All projects; a project address would name none it can see.
    await signIn(page, '/live');
    const empty = page.getByRole('region', {name: 'Add a project and its sources'});
    await expect(empty.getByRole('link', {name: 'Connect Claude'})).toHaveAttribute('href', '/my-agents?connect=chats');
    await expect(empty.locator('code')).toHaveText('baton import devkit <handoff repository>');
    await expectAccessible(page);
    await empty.getByRole('button', {name: 'New project'}).click();
    const dialog = page.getByRole('dialog', {name: 'New project'});
    await expect(dialog.getByLabel('Team', {exact: true})).toHaveValue('team_ledger');
    await dialog.getByLabel('Team', {exact: true}).selectOption({label: 'Payments'});
    await dialog.getByLabel('Name').fill('Vendor review');
    await dialog.getByRole('button', {name: 'Create project'}).click();
    await expect(page).toHaveURL(/\/projects\/acme\/vendor-review$/);
  });

  test('the place menu ends with New project for an admin, and opens the dialog where the reader is', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    await page.getByRole('button', {name: /^EU fee launch.*change project$/}).filter({visible: true}).click();
    const panel = page.getByRole('dialog', {name: 'Change where you work'}).filter({visible: true});
    await expect(panel.getByRole('button', {name: /^Payments Payments team/})).toBeVisible();
    await expect(panel.getByRole('link', {name: /^All projects/})).toBeVisible();
    await expect(panel.getByRole('link', {name: /^Acme organization/})).toBeVisible();
    await expect(panel.getByRole('button').last()).toHaveText('New project');
    await panel.getByRole('button', {name: 'New project'}).click();
    const dialog = page.getByRole('dialog', {name: 'New project'});
    await expect(dialog.getByLabel('Team', {exact: true})).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(/\/projects\/acme\/eu-fee-launch\/live$/);
  });

  // AC-350: New project in the place menu
  test('a lead makes a project for her team from the place menu and lands on its Overview, and an old claims link is not found', async ({page, world, isMobile, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    await page.getByRole('button', {name: /^EU fee launch.*change project$/}).filter({visible: true}).click();
    await page.getByRole('dialog', {name: 'Change where you work'}).filter({visible: true}).getByRole('button', {name: 'New project'}).click();
    const dialog = page.getByRole('dialog', {name: 'New project'});
    await dialog.getByLabel('Team', {exact: true}).selectOption({label: 'Payments'});
    await dialog.getByLabel('Name').fill('EU fee launch two');
    await expect(dialog.getByLabel('Key')).toHaveValue('acme/eu-fee-launch-two');
    // No source: nothing asks for a repository or a branch.
    await expect(dialog.getByText(/remote|branch/i)).toHaveCount(0);
    const created = page.waitForRequest((request) => request.url().endsWith('/v1/projects') && request.method() === 'POST');
    await dialog.getByRole('button', {name: 'Create project'}).click();
    expect((await created).postDataJSON()).toMatchObject({key: 'acme/eu-fee-launch-two', name: 'EU fee launch two', team: 'team_payments'});
    await expect(page).toHaveURL(/\/projects\/acme\/eu-fee-launch-two$/);
    await expect(page.getByRole('heading', {level: 1})).toContainText('EU fee launch two');
    // A link copied before the project addresses changed finds nothing, and nothing redirects it.
    await page.goto('/p/acme/eu-fee-launch/claims');
    await expect(page).toHaveURL(/\/p\/acme\/eu-fee-launch\/claims$/);
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Page not found');
    expect(consoleErrors).toEqual([]);
  });

  test('a member who leads no team sees no New project', async ({page, world, isMobile}) => {
    await world('full', 'tom');
    await signIn(page, '/org/teams/team_payments');
    await expect(page.getByRole('heading', {level: 1, name: 'Payments team'})).toBeVisible();
    await expect(page.getByRole('region', {name: 'Projects'})).toBeVisible();
    await expect(page.getByRole('button', {name: 'New project'})).toHaveCount(0);
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    // On an organization page the switcher names the organization, so it offers to change where you work.
    await page.getByRole('button', {name: /change where you work$/}).filter({visible: true}).click();
    const panel = page.getByRole('dialog', {name: 'Change where you work'}).filter({visible: true});
    await expect(panel.getByRole('button', {name: /^Payments Payments team/})).toBeVisible();
    await expect(panel.getByRole('button', {name: 'New project'})).toHaveCount(0);
  });

  test('chooses an organization after signing in, and says when a membership is not active', async ({page, world}) => {
    await world('full', 'lea');
    // A sign-in that names no organization of the person's several leaves a pending sign-in and its CSRF cookie.
    await page.goto('/auth/login?choose=true&return_to=%2Finbox');
    await page.waitForURL((url) => url.pathname === '/choose-organization');
    await expect(page.getByRole('heading', {level: 1, name: 'Choose an organization'})).toBeVisible();
    await expect(page.locator('.lead')).toHaveText('You signed in as lea@acme.example, who belongs to 3 organizations here.');
    await page.getByRole('button', {name: 'Northwind'}).click();
    await expect(page.getByRole('alert')).toContainText('Your membership of Northwind is not active');
    // The choice goes through only with the X-Baton-CSRF header that echoes the pending sign-in's cookie.
    const chosen = page.waitForRequest((request) => request.url().endsWith('/auth/organizations/acme:choose'));
    await page.getByRole('button', {name: 'Acme'}).click();
    expect((await chosen).headers()['x-baton-csrf']).toBe('csrf-signin-fixture');
    await page.waitForURL((url) => url.pathname === '/inbox');
  });
});
