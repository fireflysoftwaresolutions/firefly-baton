import {expect, expectAccessible, realId, realServer, settled, signIn, signInTo, test} from './support.ts';

test.describe('Inbox', () => {
/** Why a flow runs on the fixture world only: the real server's demo world does not hold what it reads yet. */
const unseeded = (what: string) => `The real server's demo world has no ${what} yet.`;
const FULL_INBOX = unseeded('inbox of the fixture’s twelve waiting items');

  // AC-351: the console opens on the Inbox with the reader's zone, her first project's place block and the organization's foot
  test('opens on the Inbox after sign-in, with the seven modules, and Live and the plan show no Needs you list', async ({page, world, isMobile, consoleErrors}) => {
    test.skip(realServer, FULL_INBOX);
    await world('full', 'lea');
    // The sign-in returns to the console's home, which is the Inbox.
    await page.goto('/auth/login?return_to=%2F');
    await page.waitForURL((url) => url.pathname === '/inbox');
    await expect(page.getByRole('heading', {level: 1})).toHaveText('Inbox');
    if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
    const side = isMobile ? page.getByRole('dialog', {name: 'Menu'}) : page.getByRole('navigation', {name: 'Main'}).first();
    const labels = (zone: string) => side.getByRole('region', {name: zone}).locator('.nav-list a .nav-label');
    await expect(labels('You')).toHaveText([/^Inbox/, 'My work', 'My agents']);
    const inbox = side.getByRole('region', {name: 'You'}).getByRole('link', {name: /^Inbox/});
    await expect(inbox).toHaveAccessibleName(/12 waiting/);
    await expect(inbox).toContainText('12');
    // Her team's first active project, in name order: EU fee launch of the Payments team.
    await expect(side.getByRole('region', {name: 'Project EU fee launch'}).locator('.place-switch .name')).toHaveText('EU fee launch');
    await expect(labels('Project EU fee launch')).toHaveText(['Overview', 'Work', 'Live', 'History', 'Settings']);
    await expect(side.locator('.side-foot a').first()).toHaveText(/^\s*Acme\s*Organization\s*$/);
    for (const path of ['/projects/acme/eu-fee-launch/live', '/plans/P-ii8w0plan01']) {
      await page.goto(path);
      await expect(page.getByRole('heading', {level: 1})).toBeVisible();
      await expect(page.getByRole('region', {name: 'Needs you'})).toHaveCount(0);
      await expect(page.getByRole('heading', {name: 'Needs you'})).toHaveCount(0);
    }
    await page.goto('/projects/acme/eu-fee-launch/live');
    // A wait is a note on the row it concerns: one line at 1440 px; a phone wraps the sentence rather than cut its link.
    const notes = page.locator('.wait-note').filter({visible: true});
    await expect(notes.first()).toBeVisible();
    for (const note of await notes.all()) {
      const lines = await note.evaluate((one) => Math.round(one.getBoundingClientRect().height / parseFloat(getComputedStyle(one).lineHeight)));
      expect(lines).toBe(isMobile ? 2 : 1);
    }
    expect(consoleErrors).toEqual([]);
  });

  test('gives a research handoff to the latest chat the receiver used there, with ChatGPT as the other choice', async ({page, world}) => {
    await world('full', 'ben', ['inb_study']);
    await signInTo(page, '/inbox/inb_study');
    const detail = page.locator('dialog.sheet');
    // One heading, the sheet's title, with the Seen chip beside it: never Handoff and Handoff from Lea Park.
    await expect(detail.getByRole('heading', {level: 2})).toHaveText(['Handoff from Lea Park']);
    await expect(detail.locator('.sheet-head')).toContainText('Seen');
    await expect(detail.locator('.sub')).toContainText(/\(in \d+ h\)\. Lea sees that you opened it\./);
    const carries = detail.locator('.carries');
    await expect(carries).toContainText('EU fee study.docx › Market sizing/Europe');
    await expect(carries).toContainText('Question: eu-fees-de');
    const pick = detail.getByRole('group', {name: 'Give the claims to'});
    await expect(pick.getByRole('radio', {name: /Claude Cowork/})).toBeChecked();
    await expect(pick.getByRole('radio', {name: /ChatGPT/})).not.toBeChecked();
    await expect(detail.locator('.outcome')).toContainText('Market sizing/Europe in EU fee study.docx and Question: eu-fees-de');
    // The one action the handoff asks for stays in view at the sheet's foot, at every width, before any scroll.
    await expect(detail.getByRole('button', {name: 'Accept handoff'})).toBeInViewport({ratio: 1});
    await detail.getByRole('button', {name: 'Accept handoff'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Accepted.'})).toContainText('Market sizing/Europe in EU fee study.docx');
  });

  test('leads with a research handoff and a document ask, each opened by its id', async ({page, world, consoleErrors}) => {
    await world('research-handoff', 'lea');
    await signIn(page, '/inbox');
    const waiting = page.getByRole('region', {name: 'Waiting for you'}).locator('a.row-link');
    await expect(waiting.nth(0)).toHaveAttribute('href', '/inbox/inb_research_handoff');
    await expect(waiting.nth(1)).toHaveAttribute('href', '/inbox/inb_eu_request');
    // Ana's handoff carries her research item, her two claims on its questions and the run she owns, then her notes.
    await page.goto('/inbox/inb_research_handoff');
    const detail = page.locator('dialog.sheet');
    await expect(detail.getByRole('heading', {level: 2})).toHaveText(['Handoff from Ana Ruiz']);
    const carries = detail.locator('.carries');
    await expect(carries.getByRole('link', {name: 'EU fee benchmarks'})).toHaveAttribute('href', '/items/RS-ii8vx2k4m9pq');
    await expect(carries.locator('.work .sub')).toHaveText('Research · EU fee launch');
    await expect(carries).toContainText('Question: eu-fees-de');
    await expect(carries).toContainText('Topic: interchange-caps');
    await expect(carries.locator('li').last()).toHaveText('Run “EU fee benchmarks”');
    await expect(detail).toContainText('the DE source changed since Dec 19, and the FR source is gone.');
    // Research goes to the chat Lea last used in EU fee launch, her Claude Cowork.
    await expect(detail.getByRole('group', {name: 'Give the claims to'}).getByRole('radio', {name: /Claude Cowork/})).toBeChecked();
    await expect(detail.getByRole('button', {name: 'Accept handoff'})).toBeInViewport({ratio: 1});
    // Ben's ask names the section of the document he waits for.
    await page.goto('/inbox/inb_eu_request');
    await expect(detail.getByRole('heading', {level: 2})).toHaveText(['Ben Okafor asks for 3 Fees by country in EU fee report.docx']);
    await expect(detail).toContainText('Paste the EU volumes table into the fees section.');
    await expect(detail.getByRole('button', {name: 'Hand it over…'})).toBeVisible();
    expect(consoleErrors).toEqual([]);
  });

  test('keeps the side column and an open sheet whole while a long inbox scrolls to its end', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signInTo(page, '/inbox/inb_handoff');
    const sheet = page.locator('dialog.sheet');
    await expect(sheet.getByRole('button', {name: 'Accept handoff'})).toBeVisible();
    const viewport = page.viewportSize()!;
    // The inbox is longer than the screen, so the page itself scrolls.
    expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBeGreaterThan(viewport.height);
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
    if (!isMobile) {
      // The side column fills the screen below the header at the end of the page, as at its top.
      const header = (await page.locator('header.top').boundingBox())!;
      const side = (await page.locator('.app > nav.side').boundingBox())!;
      expect(Math.abs(side.y - (header.y + header.height))).toBeLessThanOrEqual(1);
      expect(side.y + side.height).toBeGreaterThanOrEqual(viewport.height - 1);
    }
    // The sheet's actions stay on screen, and the sheet never scrolls sideways.
    await expect(sheet.getByRole('button', {name: 'Accept handoff'})).toBeInViewport({ratio: 1});
    await expect(sheet.getByRole('button', {name: 'Decline…'})).toBeInViewport({ratio: 1});
    expect(await sheet.evaluate((dialog) => dialog.scrollWidth - dialog.clientWidth)).toBe(0);
  });

  test('quotes the run a handoff carries as one phrase, with no space inside the quotes', async ({page, world}) => {
    await world('full', 'lea');
    await signInTo(page, '/inbox/inb_handoff');
    const run = page.locator('dialog.sheet .carries li').filter({hasText: 'Refunds split'});
    await expect(run).toHaveText('Run “Refunds split”');
    // The quotes sit against the name: the gap between each quote and the name is the font's, under 2 px.
    const gaps = await run.evaluate((line) => {
      const name = line.querySelector('bdi')!.getBoundingClientRect();
      const edge = (node: Node, from: number, to: number) => {
        const range = document.createRange();
        range.setStart(node, from);
        range.setEnd(node, to);
        return range.getBoundingClientRect();
      };
      const before = line.firstChild!;
      const after = line.lastChild!;
      return [name.left - edge(before, before.textContent!.length - 1, before.textContent!.length).right, edge(after, 0, 1).left - name.right];
    });
    for (const gap of gaps) expect(gap).toBeLessThan(2);
  });

  test('opens and closes items where the reader scrolled to, and gives focus to the row of the last one shown', async ({page, world}) => {
    test.skip(realServer, FULL_INBOX);
    await world('full', 'lea');
    await signIn(page, '/inbox');
    const rows = page.locator('.inbox-lists a.row-link');
    await expect(rows).toHaveCount(17);
    // A row near the end of the list, scrolled to: the page is far from its top.
    await rows.nth(12).scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(200);
    await rows.nth(12).click();
    const sheet = page.locator('dialog.sheet');
    await expect(sheet.locator('.sheet-head h2')).toBeFocused();
    const first = (await rows.nth(12).getAttribute('href'))!;
    await expect(page).toHaveURL((url) => url.pathname + url.search === first);
    // The list stays where it was while the sheet shows the item.
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(200);
    await expect(rows.nth(12)).toBeInViewport();
    // j shows the next item; closing gives focus to its row, not to the one first clicked.
    await page.keyboard.press('j');
    const next = (await rows.nth(13).getAttribute('href'))!;
    await expect(page).toHaveURL((url) => url.pathname + url.search === next);
    await expect(rows.nth(13)).toBeInViewport();
    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    await expect(page).toHaveURL((url) => url.pathname + url.search === '/inbox');
    await expect(rows.nth(13)).toBeFocused();
    await expect(rows.nth(13)).toBeInViewport();
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(200);
  });

  test('paints the side column the whole height of a full-page capture, as the screen shows it while scrolling', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'A phone has no side column.');
    // The capture must be taller than the screen: an inbox as long as the fixture's.
    test.skip(realServer, FULL_INBOX);
    await world('full', 'lea');
    await signIn(page, '/inbox');
    await expect(page.getByRole('region', {name: 'Waiting for you'})).toBeVisible();
    const shot = await page.screenshot({fullPage: true});
    // The picture's pixel near its bottom, inside the side column, read in a blank page (no image library needed):
    // the real server's Content Security Policy refuses a data: image in the console's own page.
    const blank = await page.context().newPage();
    const {height, below} = await blank.evaluate(async (data) => {
      const image = new Image();
      image.src = `data:image/png;base64,${data}`;
      await image.decode();
      const canvas = document.createElement('canvas');
      canvas.width = image.width;
      canvas.height = image.height;
      const context = canvas.getContext('2d')!;
      context.drawImage(image, 0, 0);
      const [r, g, b] = context.getImageData(40, image.height - 20, 1, 1).data;
      return {height: image.height, below: `rgb(${r}, ${g}, ${b})`};
    }, shot.toString('base64'));
    await blank.close();
    expect(height).toBeGreaterThan(page.viewportSize()!.height);
    const column = await page.evaluate(() => getComputedStyle(document.querySelector('.app > nav.side')!).backgroundColor);
    expect(below).toBe(column);
  });

  test('tells the reader of her new device and her new team role for information, asking nothing of her', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/inbox');
    const information = page.getByRole('region', {name: 'For your information'});
    await expect(information.getByRole('link', {name: 'A new local device was registered (macos, from 127.0.0.0/24); revoke it if it is not yours.'})).toBeVisible();
    await expect(information.getByRole('link', {name: 'You are now a lead of the team Payments.'})).toBeVisible();
    await expect(page.getByRole('region', {name: 'Waiting for you'}).getByRole('link', {name: /^A new local device|^You are now a lead/})).toHaveCount(0);
  });

  test('names who sent each row whole with its time, and on a phone wraps the meta line rather than cut its deadline', async ({page, world, isMobile}) => {
    // On the real server a request's deadline falls on another day (due Dec 25, 22:14), wider than the fixture's
    // times of today, beside a long kind word (Handoff request): the row still names who sent it whole.
    await world('full', 'lea');
    await signIn(page, '/inbox');
    // Both cards: For your information holds the dated times (Dec 20, 16:40), the widest the time column shows.
    const rows = page.locator('bt-inbox-item');
    await expect(rows.first()).toBeVisible();
    const cut = await rows.evaluateAll((items) =>
      items.flatMap((item) =>
        [...item.querySelectorAll<HTMLElement>('.sender, .deadline, .since, .kindword, .project, .cell.end .trunc')]
          .filter((part) => {
            // The text's own laid-out width, in fractions of a pixel: scrollWidth rounds, so a name cut by less than
            // a pixel still shows its ellipsis while scrollWidth equals clientWidth.
            const text = document.createRange();
            text.selectNodeContents(part);
            const box = part.getBoundingClientRect();
            return text.getBoundingClientRect().width > box.width + 0.01 || box.right > item.getBoundingClientRect().right + 0.01;
          })
          .map((part) => part.textContent?.trim()),
      ),
    );
    expect(cut, isMobile ? 'parts cut at 390 px' : 'parts cut at 1440 px').toEqual([]);
  });

  test('keeps the last claim choice clear of the handoff’s action bar when the arrow keys reach it on a phone (WCAG 2.4.11)', async ({page, world}) => {
    // The real server's handoff sheet is taller than the fixture's, so there the arrow key scrolls the sheet: the focused
    // choice still stops clear of the sticky action bar.
    await page.setViewportSize({width: 390, height: 844});
    await world('full', 'lea');
    await signInTo(page, '/inbox/inb_handoff');
    const sheet = page.locator('dialog.sheet');
    await expect(sheet.getByRole('button', {name: 'Accept handoff'})).toBeVisible();
    await page.waitForFunction(() => document.getAnimations().every((animation) => animation.playState !== 'running'));
    const radios = sheet.getByRole('group', {name: 'Give the claims to'}).getByRole('radio');
    const count = await radios.count();
    await sheet.getByRole('group', {name: 'Give the claims to'}).getByRole('radio', {checked: true}).focus();
    for (let step = 1; step < count; step++) await page.keyboard.press('ArrowDown');
    await expect(radios.last()).toBeFocused();
    const [last, bar] = await Promise.all([radios.last().boundingBox(), sheet.locator('.detail .actions').boundingBox()]);
    expect(last!.y + last!.height).toBeLessThanOrEqual(bar!.y);
  });

  test('casts the side sheet’s shadow to its left only, so a full-page capture shows one clean sheet column', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'A phone’s sheet covers the screen; it sits beside nothing.');
    await world('full', 'lea');
    await signInTo(page, '/inbox/inb_handoff');
    await expect(page.locator('dialog.sheet').getByRole('button', {name: 'Accept handoff'})).toBeVisible();
    // The sheet has slid in: its shadow is where it stays.
    await page.waitForFunction(() => document.getAnimations().every((animation) => animation.playState !== 'running'));
    const viewport = page.viewportSize()!;
    const shot = await page.screenshot({fullPage: true});
    // The sheet's column for 48 px below the screen's height, where a full-page capture ends the fixed sheet,
    // against its ground at the page's end: how far the darkest of those pixels is from the ground, per channel.
    // Read in a blank page: the real server's Content Security Policy refuses a data: image in the console's own page.
    const blank = await page.context().newPage();
    const darkest = await blank.evaluate(
      async ({data, x, y}) => {
        const image = new Image();
        image.src = `data:image/png;base64,${data}`;
        await image.decode();
        const canvas = document.createElement('canvas');
        canvas.width = image.width;
        canvas.height = image.height;
        const context = canvas.getContext('2d')!;
        context.drawImage(image, 0, 0);
        const at = (top: number) => [...context.getImageData(x, top, 1, 1).data.slice(0, 3)];
        const ground = at(image.height - 16);
        let most = 0;
        for (let top = y + 1; top <= y + 48; top++) most = Math.max(most, ...at(top).map((channel, index) => Math.abs(channel - ground[index])));
        return most;
      },
      {data: shot.toString('base64'), x: viewport.width - 200, y: viewport.height},
    );
    await blank.close();
    // No shadow band: the same ground as at the page's end.
    expect(darkest).toBe(0);
  });

  test('lists what waits, the lessons to confirm among it (D69), then what is for information', async ({page, world, consoleErrors}) => {
    test.skip(realServer, FULL_INBOX);
    await world('full', 'lea');
    await signIn(page, '/inbox');
    await expect(page).toHaveTitle('Inbox · baton');
    await expect(page.locator('.page-head .trail')).toHaveText('You');
    await expect(page.locator('.answer')).toHaveText(/^12 things wait for you; .+ ends first, at 12:00$/);
    await expect(page.locator('.card.list h2')).toHaveText(['Waiting for you', 'For your information']);
    const region = page.getByRole('region', {name: 'Waiting for you'});
    const waiting = region.locator('a.row-link');
    await expect(waiting).toHaveCount(12);
    // An admin is asked to merge the devkit import's placeholder; its detail opens its row in People, with no Done.
    await expect(region.locator('bt-inbox-item').filter({has: page.locator('a[href="/inbox/inb_placeholder"]')})).toContainText('Placeholder to merge');
    // Each row names its project after who sent it; a deadline shows once, on that line (D470).
    const line = (href: string) => region.locator('bt-inbox-item').filter({has: page.locator(`a[href="${href}"]`)}).locator('.cell.quiet');
    await expect(line('/inbox/inb_decision')).toHaveText('Ben Okafor, Decision · Payments · due 17:00');
    await expect(line('/inbox/inb_eu_decision')).toHaveText('Ana Ruiz, Decision · EU fee launch');
    await expect(region.getByRole('link', {name: /Round JPY refunds up or down\?$/})).toBeVisible();
    // Lessons to confirm are an ask for those who may confirm them, saying who wrote them (D69).
    await expect(region.getByRole('link', {name: 'Lessons to confirm: Confirm 2,403 agent lessons for Payments'})).toBeVisible();
    await expect(line('/inbox/inb_lessons')).toHaveText('From 3 agents and the import · Payments');
    await expect(line('/inbox/inb_eu_lessons')).toHaveText('From Ana’s, Ben’s and your agents · EU fee launch');
    // One name for a request to take work, and each link says its kind once.
    await expect(page.getByRole('link', {name: 'Ana asks to take Source review for FR fees'})).toBeVisible();
    await expect(waiting.first()).toHaveAttribute('href', '/inbox/inb_eu_request');
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('accepts a handoff, giving the claims to the latest Claude Code or Codex session', async ({page, world}) => {
    // The sheet names the carried run by its goal, and after the answer it opens the next item that waits, Ben's
    // commit to approve.
    await world('full', 'lea', ['inb_handoff']);
    const live = page.waitForResponse((response) => new URL(response.url()).pathname === '/v1/sessions' && new URL(response.url()).searchParams.get('live') === 'true');
    await signInTo(page, '/inbox/inb_handoff');
    const detail = page.locator('dialog.sheet');
    await expect(detail.getByRole('heading', {name: 'Handoff from Ana Ruiz'})).toBeVisible();
    await expect(detail.getByText('Seen', {exact: true})).toBeVisible();
    // Each live session names the surface it runs on, as the server's surface_of does: the sentence below names the chat by it.
    const sessions = ((await (await live).json()) as {items: {host_kind: string; agent: {label: string}; surface?: string}[]}).items;
    expect(sessions.map((session) => [session.agent.label, session.host_kind, session.surface])).toEqual(
      expect.arrayContaining([
        ['Claude Code', 'claude-code', 'Claude Code'],
        ['Claude Cowork', 'mcp:claude-ai', 'claude.ai'],
      ]),
    );
    // What it carries: the run by its goal, and the claims as riding in the handoff rather than on a lease.
    const carries = detail.locator('.carries');
    await expect(carries).toContainText('Run “Refunds split”');
    await expect(carries.locator('bt-claim-bar').first()).toContainText('in a handoff to you until');
    const pick = detail.getByRole('group', {name: 'Give the claims to'});
    await expect(pick.getByRole('radio', {name: /Claude Code on lea-mbp/})).toBeChecked();
    await expect(pick).toContainText('A chat does not work in your checkout. Its claims end 10 minutes after its last call to baton.');
    await expect(detail.locator('.outcome')).toContainText('When you accept, Claude Code on lea-mbp holds src/api/** and docs/refunds.md with new tokens');
    await expect(detail.locator('.outcome')).toContainText('Ben Okafor keeps waiting for src/api/users.py, now behind you.');
    // Lea's chat agent keeps its own name, Claude Cowork, in the choices; in a sentence it is her Claude chat (AC-434, D1039).
    await pick.getByRole('radio', {name: /Claude Cowork/}).check();
    await expect(detail.locator('.outcome')).toContainText('When you accept, your Claude chat holds src/api/** and docs/refunds.md while you use it.');
    await pick.getByRole('radio', {name: /Claude Code on lea-mbp/}).check();
    // The item after the handoff in the list: the fixture's approval, or whatever the real server's fuller inbox lists.
    const handoff = `/inbox/${await realId(page, 'inb_handoff')}`;
    const waiting = await page.getByRole('region', {name: 'Waiting for you'}).getByRole('link').evaluateAll((links) => links.map((link) => link.getAttribute('href')));
    const following = realServer ? waiting[waiting.indexOf(handoff) + 1] : '/inbox/inb_approval';
    expect(waiting).toContain(handoff);
    await detail.getByRole('button', {name: 'Accept handoff'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Accepted.'})).toHaveText('Accepted. Claude Code on lea-mbp holds src/api/** and docs/refunds.md now.');
    // The sheet moves on to the next item that waits (D167), its heading focused so a screen reader names it.
    await expect(page).toHaveURL((url) => url.pathname === following);
    await expect(detail.locator('.sheet-head h2')).toBeFocused();
  });

  test('puts the sheet’s chips under its title on a phone, so the title keeps the width it needs', async ({page, world}) => {
    // A phone's width, in either project: at 1440 px the chips sit beside the title.
    await page.setViewportSize({width: 390, height: 844});
    await world('full', 'lea');
    await signInTo(page, '/inbox/inb_approval');
    const sheet = page.locator('dialog.sheet');
    // Measure once the approval has loaded and the sheet has slid in. The loading skeleton breathes without end until
    // the approval arrives, and its removal cancels that animation, so waiting on every animation's end fails when it
    // is slow.
    await expect(sheet.getByRole('group', {name: 'Approve against these checks'})).toBeVisible();
    await settled(page);
    const [title, chips] = await sheet.locator('.sheet-head h2, .sheet-head [sheet-chips]').evaluateAll((all) => all.map((one) => one.getBoundingClientRect().toJSON() as DOMRect));
    const lines = await sheet.locator('.sheet-head h2').evaluate((h2) => Math.round(h2.getBoundingClientRect().height / parseFloat(getComputedStyle(h2).lineHeight)));
    // "Approve commit 7e8f9a0?" on at most two lines, never its id alone on a third, with the chips under it.
    expect(lines).toBeLessThanOrEqual(2);
    expect(chips.top).toBeGreaterThanOrEqual(title.bottom);
    // Close stays on the title's line, not pushed under the chips.
    const close = await sheet.getByRole('button', {name: 'Close'}).evaluate((one) => one.getBoundingClientRect().toJSON() as DOMRect);
    expect(close.bottom).toBeLessThanOrEqual(chips.top);
    expect(Math.abs(close.top - title.top)).toBeLessThanOrEqual(4);
  });

  test('opens the handoff from the notice that its claims were released (AC-391, AC-405)', async ({page, world, consoleErrors}) => {
    await world('handoff-released', 'lea');
    await signIn(page, '/inbox/inb_released');
    const sheet = page.locator('dialog.sheet');
    await expect(sheet).toContainText("2 claims left Ana Ruiz's handoff because Ana Ruiz's device ana-mbp was reported lost: src/api/**, docs/refunds.md");
    const open = sheet.locator('.detail .actions').getByRole('link', {name: 'Open the handoff'});
    await expect(open).toHaveAttribute('href', '/inbox/hof_refunds');
    await expectAccessible(page, 'bt-inbox-detail');
    await open.click();
    await expect(page).toHaveURL(/\/inbox\/hof_refunds$/);
    await expect(sheet.locator('.sheet-head h2')).toContainText('Ana Ruiz');
    expect(consoleErrors).toEqual([]);
  });

  test('closes an item’s sheet with its chips without an error in the console', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signInTo(page, '/inbox/inb_approval');
    const sheet = page.locator('dialog.sheet');
    await expect(sheet.locator('.sheet-head bt-state-chip')).toHaveCount(2);
    await sheet.getByRole('button', {name: 'Close'}).click();
    await expect(page).toHaveURL(/\/inbox$/);
    await expect(sheet).toBeHidden();
    expect(consoleErrors).toEqual([]);
  });

  test('keeps the sheet title’s state chips apart, so a result’s state and its source read as two', async ({page, world}) => {
    await world('full', 'lea');
    await signInTo(page, '/inbox/inb_approval');
    const chips = page.locator('dialog.sheet .sheet-head bt-state-chip');
    await expect(chips).toHaveText(['Passed', 'Observed']);
    // The sheet slides in: measure both chips in one frame once the approval has loaded and the sheet has stopped, or the
    // move between two reads shows. The chips come from the list, so they show while the approval still loads.
    await expect(page.locator('dialog.sheet').getByRole('group', {name: 'Approve against these checks'})).toBeVisible();
    await settled(page);
    const [passed, observed] = await chips.evaluateAll((all) => all.map((one) => one.getBoundingClientRect().toJSON() as DOMRect));
    // The design system's gap between chips (--space-2), on one line (tops within a pixel) or when they wrap.
    if (Math.abs(observed.y - passed.y) < 1) expect(observed.x - (passed.x + passed.width)).toBeGreaterThanOrEqual(8);
    else expect(observed.y - (passed.y + passed.height)).toBeGreaterThanOrEqual(8);
  });

  test('declines a handoff with a reason and says where the claims go', async ({page, world}) => {
    await world('full', 'lea', ['inb_handoff']);
    await signInTo(page, '/inbox/inb_handoff');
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

  test('keeps a short item’s action at the sheet’s foot, where a long one has it', async ({page, world}) => {
    await world('full', 'lea', ['inb_decision']);
    await signInTo(page, '/inbox/inb_decision');
    const sheet = page.locator('dialog.sheet');
    const row = sheet.locator('.detail .actions').filter({has: page.getByRole('button', {name: 'Decide'})});
    await expect(row).toBeVisible();
    // The decision is short: its Decide row still ends where the sheet's content ends, at the sheet's bottom.
    const gap = await sheet.evaluate((dialog) => {
      const action = dialog.querySelector('.detail form .actions')!.getBoundingClientRect();
      const below = [dialog.querySelector('.detail')!, dialog.querySelector('.sheet-body')!].reduce((sum, part) => sum + parseFloat(getComputedStyle(part).paddingBottom), 0);
      return dialog.getBoundingClientRect().bottom - action.bottom - below;
    });
    expect(Math.abs(gap)).toBeLessThanOrEqual(1);
  });

  test('decides with the recommended option preselected', async ({page, world}) => {
    await world('full', 'lea', ['inb_decision']);
    const opened = await signInTo(page, '/inbox/inb_decision');
    const detail = page.locator('dialog.sheet');
    // The item after the decision in Waiting for you, in the server's order (the list wraps to its start): the sheet
    // opens it next (D167). In the fixture world that is Cara Lind's request.
    await expect(page.getByRole('region', {name: 'Waiting for you'}).locator(`a.row-link[href="${opened}"]`)).toHaveCount(1);
    const waiting = await page.getByRole('region', {name: 'Waiting for you'}).locator('a.row-link').evaluateAll((links) => links.map((link) => link.getAttribute('href')!));
    const at = waiting.indexOf(opened);
    expect(at, `${opened} waits for Lea`).toBeGreaterThanOrEqual(0);
    const next = [...waiting.slice(at + 1), ...waiting.slice(0, at)][0];
    const nextName = await page.locator(`a.row-link[href="${next}"]`).first().textContent();
    const options = detail.getByRole('group', {name: 'Round JPY refunds up or down?'});
    await expect(options.getByRole('radio', {name: /Round half to even/})).toBeChecked();
    await expect(options).toContainText('Recommended');
    // Each option says who wrote it (R6.3).
    await expect(options.locator('.option-by')).toHaveText(['Written by Ben Okafor', 'Written by Ben Okafor']);
    await options.getByRole('radio', {name: /Round half up/}).check();
    await detail.getByRole('button', {name: 'Decide'}).click();
    await expect(page.locator('bt-toasts').getByRole('status')).toHaveText('Decided: A.');
    await expect(page).toHaveURL((url) => url.pathname === next);
    await expect(detail.locator('.sheet-head h2')).toBeFocused();
    if (!realServer) {
      expect(next).toBe('/inbox/inb_request');
      await expect(detail.getByRole('heading', {name: 'Cara Lind asks for src/ledger/export.py'})).toBeFocused();
    }
    expect(nextName, 'the next item is another row than the decision').not.toMatch(/Round JPY refunds/);
  });

  // AC-135 (the console's part): a decision asked in an initiative reaches its addressee, marked with the initiative
  test('brings a decision asked in an initiative to its addressee, marked with the initiative, and records her answer', async ({page, world, consoleErrors}) => {
    test.skip(realServer, unseeded('decision asked in an initiative'));
    await world('full', 'ana');
    await signIn(page, '/inbox');
    const region = page.getByRole('region', {name: 'Waiting for you'});
    const ask = region.locator('a.row-link[href="/inbox/inb_refunds_decision"]');
    await expect(ask).toHaveAccessibleName('Decision: Keep the original currency on partial refunds?');
    // Where a project would be, the initiative, said to be one: never no place at all.
    await expect(region.locator('bt-inbox-item').filter({has: page.locator('a[href="/inbox/inb_refunds_decision"]')}).locator('.cell.quiet')).toHaveText('Ben Okafor, Decision · Refunds v2 initiative · due Dec 22, 12:00');
    await ask.click();
    const sheet = page.locator('dialog.sheet');
    await expect(sheet.locator('.detail > .sub')).toHaveText(/^\s*Asked by Ben Okafor in the Refunds v2 initiative · 10:24\s*$/);
    const options = sheet.getByRole('group', {name: 'Keep the original currency on partial refunds?'});
    await expect(options.getByRole('radio', {name: /Refund in the currency the customer paid in/})).toBeChecked();
    await expectAccessible(page);
    await sheet.getByRole('button', {name: 'Decide'}).click();
    await expect(page.locator('bt-toasts').getByRole('status')).toHaveText('Decided: A. Nothing else waits for you.');
    await expect(page.locator('.answer')).toHaveText('Nothing waits for you');
    // Done keeps it, still marked with its initiative, and the decision records her option and her.
    await page.getByRole('navigation', {name: 'Inbox views'}).getByRole('link', {name: 'Done'}).click();
    const done = page.locator('a.row-link[href="/inbox/inb_refunds_decision?tab=done"]');
    await expect(page.locator('bt-inbox-item').filter({has: done}).locator('.cell.quiet')).toContainText('Decision · Refunds v2 initiative');
    await done.click();
    await expect(sheet.locator('bt-banner')).toContainText('You decided A at');
    expect(consoleErrors).toEqual([]);
  });

  test('answers a request to take work from its row, then opens the next ask', async ({page, world, consoleErrors}) => {
    test.skip(realServer, unseeded('lessons to confirm, the ask that follows the take request'));
    await world('full', 'lea');
    await signIn(page, '/inbox');
    await page.getByRole('region', {name: 'Waiting for you'}).getByRole('link', {name: 'Ana asks to take Source review for FR fees'}).click();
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
    // The next item of Waiting for you in the server's order: the lessons request, which waits like any ask.
    await expect(page).toHaveURL(/\/inbox\/inb_lessons$/);
    await expect(detail.locator('.sheet-head h2')).toBeFocused();
    await expect(page.getByRole('region', {name: 'Waiting for you'}).locator('a.row-link[href="/inbox/inb_eu_take"]')).toHaveCount(0);
    expect(consoleErrors).toEqual([]);
  });

  test('closes the sheet after the last answer and says nothing else waits', async ({page, world}) => {
    test.skip(realServer, unseeded('team assignment of Partial refunds for Ben, nor the study handoff under it'));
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
    await world('full', 'lea', ['inb_request']);
    await signInTo(page, '/inbox/inb_request');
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
    await signInTo(page, '/inbox/inb_plan');
    const detail = page.locator('dialog.sheet');
    await expect(detail).toContainText('The console does not approve plans yet.');
    await expect(detail.locator('bt-command code')).toHaveText(`baton plan approve ${await realId(page, 'P-ii8hmdz02jjq')} --version 5`);
    await expect(detail.getByRole('button', {name: 'Answer'})).toHaveCount(0);
  });

  test('says nothing waits, and what to do when the inbox cannot load', async ({page, world}) => {
    await world('empty', 'lea');
    await signIn(page, '/inbox');
    await expect(page.locator('.answer')).toHaveText('Nothing waits for you');
    await expect(page.getByRole('heading', {name: 'What arrives here'})).toBeVisible();
    // A screen this short fits the window: nothing scrolls, not even by a pixel.
    expect(await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight)).toBe(0);
    await page.route('**/v1/inbox?*', (route) =>
      route.fulfill({status: 500, contentType: 'application/problem+json', body: JSON.stringify({type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 500})}),
    );
    await page.reload();
    await expect(page.getByRole('alert')).toContainText('Handoffs and requests still end on time. Answer them from your agent or the CLI if this lasts.');
  });
});
