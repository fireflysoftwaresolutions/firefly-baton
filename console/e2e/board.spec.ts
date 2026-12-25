import {FIXTURE, emitLive, expect, expectAccessible, realServer, signIn, test} from './support.ts';

test.describe('Live', () => {
  test.skip(realServer, 'The board flows run on the fixture world until the server seeds the same moment.');

  test('answers who and which agents work on what in EU fee launch, and what waits for the reader', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    await expect(page.getByRole('heading', {level: 1, name: 'Live'})).toBeVisible();
    await expect(page).toHaveTitle('Live · EU fee launch · baton');
    await expect(page.locator('.page-head .context')).toHaveText('5 people and 7 agents in EU fee launch; Ben waits for 3 Fees by country');
    // People and In use are the two views of one moment (D263); the Inbox is the only list of what waits (D250).
    // Lea herself holds the launch checklist from a terminal: a seventh thing in use, and no agent (D726).
    await expect(page.getByRole('navigation', {name: 'Views of now'}).getByRole('link')).toHaveText(['People5', 'In use8']);
    await expect(page.getByRole('region', {name: 'Needs you'})).toHaveCount(0);
    // The reader's own person first (D526), then people in someone's way, then by name; never by activity or output.
    const people = page.getByRole('region', {name: 'People'});
    await expect(people.locator('article > header h3')).toHaveText(['Lea Park (you)', 'Ben Okafor', 'Ana Ruiz', 'Cara Lind', 'Tom Nguyen']);
    // The holder is amber, and every agent names its person.
    await expect(people.getByRole('button', {name: /^3 Fees by country, section of EU fee report\.docx, exclusive, advisory, held by you/})).toHaveCSS('background-color', 'rgb(255, 179, 74)');
    await expect(people.getByRole('img', {name: 'Codex, working for Ben Okafor'})).toBeVisible();
    await expect(people.getByText('No heartbeat for 9 min; its claim lapses at 10:43')).toBeVisible();
    // A wait shows on the row it concerns, and the Inbox answers it.
    const wait = people.locator('.wait-note').filter({hasText: 'Waits for you'});
    await expect(wait).toHaveText('Waits for you, first in line since 10:31 · Answer in your inbox');
    await expect(wait.getByRole('link', {name: 'Answer in your inbox'})).toHaveAttribute('href', /^\/inbox\/inb_/);
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('shows Ben’s ChatGPT on the Fee model sheet beside his Claude Cowork in Fee pricing study, both chat apps by name', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/fee-pricing/live');
    const ben = page.getByRole('region', {name: 'People'}).locator('article').filter({has: page.locator('header h3', {hasText: 'Ben Okafor'})});
    await expect(ben.getByRole('img', {name: 'ChatGPT, working for Ben Okafor'})).toBeVisible();
    await expect(ben.getByRole('img', {name: 'Claude Cowork, working for Ben Okafor'})).toBeVisible();
    await expect(ben.getByRole('button', {name: /^Fee model\.xlsx, document, exclusive/})).toBeVisible();
    expect(consoleErrors).toEqual([]);
  });

  test('draws the work board and a session sheet with no style attribute a strict style policy would block', async ({page, world, isMobile}) => {
    test.skip(isMobile, 'The same markup at both widths.');
    await world('full', 'lea');
    // The policy the server sends while it trials strict styles: report only, so the page still works and says what breaks.
    await page.route('**/*', async (route) => {
      if (route.request().resourceType() !== 'document') return route.fallback();
      const response = await route.fetch({maxRedirects: 0});
      if (response.status() >= 300 && response.status() < 400) return route.fulfill({response});
      const html = (await response.text()).replaceAll('BATON_CSP_NONCE', 'trialnonce');
      await route.fulfill({response, body: html, headers: {...response.headers(), 'content-security-policy-report-only': "style-src-attr 'none'"}});
    });
    await page.addInitScript(() => {
      (window as unknown as {violations: string[]}).violations = [];
      document.addEventListener('securitypolicyviolation', (event) => (window as unknown as {violations: string[]}).violations.push(`${event.violatedDirective} ${(event.target as Element)?.outerHTML?.slice(0, 80) ?? ''}`));
    });
    await signIn(page, '/projects/acme/eu-fee-launch/work');
    await expect(page.locator('[data-workboard]')).toBeVisible();
    await page.goto('/projects/acme/eu-fee-launch/live');
    const people = page.getByRole('region', {name: 'People'});
    await people.getByRole('button', {name: /^Codex on ben-xps/}).click();
    await expect(page.getByRole('dialog', {name: 'Codex on ben-xps'})).toBeVisible();
    expect(await page.evaluate(() => (window as unknown as {violations: string[]}).violations)).toEqual([]);
  });

  test('answers the person herself as the server does: her console sign-in only in her sessions, her terminal while it holds a claim, and never as an agent (D726)', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const read = async (path: string) => (await page.request.get(path)).json();
    const sessions = ((await read('/v1/sessions?member=mbr_lea&live=true')) as {items: {id: string; host_kind: string; device: {kind: string}; claims_held: number}[]}).items;
    expect(sessions.filter((one) => one.host_kind === 'direct').map((one) => [one.id, one.device.kind, one.claims_held])).toEqual([
      ['ses_lea_console', 'web_console', 0],
      ['ses_lea_terminal', 'local', 1],
    ]);
    const agents = ((await read('/v1/agents?limit=500')) as {items: {host_kind: string}[]}).items;
    expect(agents.filter((agent) => agent.host_kind === 'direct')).toEqual([]);
    const listed = (rows: {id: string}[]) => rows.map((one) => one.id).filter((id) => id === 'ses_lea_console' || id === 'ses_lea_terminal');
    const who = (await read('/v1/reports/who?project=prj_eu_fee_launch')) as {sessions: {session: {id: string}}[]};
    expect(listed(who.sessions.map((row) => row.session))).toEqual(['ses_lea_terminal']);
    const across = (await read('/v1/reports/who')) as {sessions: {session: {id: string}}[]};
    expect(listed(across.sessions.map((row) => row.session))).toEqual(['ses_lea_terminal']);
    const presence = (await read('/v1/presence?project=prj_eu_fee_launch')) as {devices: {sessions: {id: string}[]}[]};
    expect(listed(presence.devices.flatMap((entry) => entry.sessions))).toEqual(['ses_lea_terminal']);
  });

  test('lists the person herself in a terminal by her name and place, with her circle, and counts no agent for her (D726)', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    await expect(page.locator('.page-head .context')).toHaveText('5 people and 7 agents in EU fee launch; Ben waits for 3 Fees by country');
    const lea = page.getByRole('region', {name: 'People'}).locator('article').filter({has: page.locator('header h3', {hasText: 'Lea Park (you)'})});
    const terminal = lea.locator('.row-item').filter({hasText: 'Lea Park in a terminal on lea-mbp'});
    await expect(terminal).toHaveCount(1);
    await expect(terminal.locator('bt-avatar')).toHaveCount(1);
    await expect(terminal.locator('bt-agent-mark')).toHaveCount(0);
    // Her console sign-in holds nothing, so it is not someone working.
    await expect(lea).not.toContainText('in the console');
    // By keyboard: the row's button takes focus and Enter opens her session's sheet.
    await terminal.getByRole('button', {name: 'Lea Park in a terminal on lea-mbp'}).focus();
    await page.keyboard.press('Enter');
    const sheet = page.getByRole('dialog', {name: 'Lea Park in a terminal on lea-mbp'});
    // Her circle heads the sheet, where an agent's sheet has its agent mark.
    await expect(sheet.locator('.sheet-head > bt-avatar')).toHaveCount(1);
    await expect(sheet.locator('bt-agent-mark')).toHaveCount(0);
    await expectAccessible(page);
    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    await lea.locator('.row-item').filter({hasText: 'Claude Cowork'}).getByRole('button', {name: 'Claude Cowork'}).click();
    await expect(page.getByRole('dialog', {name: 'Claude Cowork'}).locator('.sheet-head > bt-agent-mark')).toHaveCount(1);
    expect(consoleErrors).toEqual([]);
  });

  test('opens the run a session works in from what it is doing', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    // Ben's Claude Cowork runs step 6 (R16.24): its row opens that step of the run.
    const doing = page.getByRole('region', {name: 'People'}).getByRole('link', {name: 'Fact check, step 6 of 8'});
    await expect(doing).toHaveCount(1);
    await expect(doing).toHaveAttribute('href', '/runs/run_01jfb0q4z6x8n2m4k6h8g0f2b1?step=6');
    // The row around it opens the session, so the link is a target of its own of at least 24 by 24 px (WCAG 2.5.8).
    const box = (await doing.boundingBox())!;
    expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(24);
    await doing.click();
    await expect(page).toHaveURL(/\/runs\/run_01jfb0q4z6x8n2m4k6h8g0f2b1\?step=6$/);
    await expect(page.getByRole('heading', {level: 1})).toHaveText('EU fee benchmarks');
    expect(consoleErrors).toEqual([]);
  });

  test('names no step on the row of the run’s owner between two activities (R16.24, AC-430)', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    // Ana's chat owns EU fee benchmarks; the server sends it run_step null and the deprecated words "6. Fact check",
    // filled from the run it owns. Between two activities only those words are left on its row.
    await page.route('**/v1/reports/who*', async (route) => {
      const response = await route.fetch();
      const report = (await response.json()) as {sessions: {session: {id: string; current_activity: unknown}}[]};
      for (const row of report.sessions) if (row.session.id === 'ses_ana_claude') row.session.current_activity = null;
      await route.fulfill({response, json: report});
    });
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const people = page.getByRole('region', {name: 'People'});
    const owner = people.locator('.row-item').filter({has: page.getByRole('button', {name: /^Claude in claude\.ai/})});
    await expect(owner.locator('.c-doing')).toHaveText('Working');
    await expect(people.getByText('6. Fact check')).toHaveCount(0);
    await expect(people.getByRole('link', {name: 'Fact check, step 6 of 8'})).toHaveCount(1);
    expect(consoleErrors).toEqual([]);
  });

  test('names a source the server knows only by its address by its last part, the whole address on hover (D902)', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    // The server names only folder and corpus sources; a git source reaches the console as its address.
    let changed = '';
    await page.route('**/v1/reports/who*', async (route) => {
      const response = await route.fetch();
      const report = (await response.json()) as {sessions: {session: {id: string; place?: {source?: {name: string} | null} | null}}[]};
      const row = report.sessions.find((one) => one.session.place?.source);
      if (row?.session.place?.source) {
        row.session.place.source.name = 'https://github.com/acme/fee-engine.git';
        changed = row.session.id;
      }
      await route.fulfill({response, json: report});
    });
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const people = page.getByRole('region', {name: 'People'});
    await expect(people.locator('.row-item').first()).toBeVisible();
    expect(changed).not.toBe('');
    const source = people.locator('.c-place').getByText('fee-engine', {exact: true});
    await expect(source).toHaveCount(1);
    await expect(people.locator('.c-place').filter({hasText: 'https://'})).toHaveCount(0);
    await source.hover();
    await expect(page.locator('.tip')).toHaveText('https://github.com/acme/fee-engine.git');
    expect(consoleErrors).toEqual([]);
  });

  test('marks a service account’s session filed under the person it acts for', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    // A service account runs Codex on ci-runner for Lea: its row sits in Lea's card, marked, never as Lea's own agent.
    // A delegated token's session carries Lea as its member, beside the service account and whom it acts for.
    await page.route('**/v1/reports/who*', async (route) => {
      const response = await route.fetch();
      const report = (await response.json()) as {sessions: {session: Record<string, unknown>; claims: unknown[]; run_step: unknown; step: unknown}[]};
      const lea = report.sessions.find((row) => (row.session['member'] as {id: string} | null)?.id === 'mbr_lea')!;
      const forge = {
        ...lea.session,
        id: 'ses_forge',
        member: lea.session['member'],
        service_account: 'sva_forge',
        on_behalf_of: lea.session['member'],
        agent: {id: 'agt_forge', host_kind: 'codex', label: 'Codex'},
        host_kind: 'codex',
        device: {id: 'dev_ci', name: 'ci-runner', kind: 'local'},
        current_activity: null,
      };
      report.sessions.push({session: forge, claims: [], run_step: null, step: null});
      await route.fulfill({response, json: report});
    });
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const card = page.getByRole('region', {name: 'People'}).locator('article').filter({has: page.getByRole('heading', {name: 'Lea Park (you)'})});
    const row = card.locator('.row-item').filter({has: page.getByRole('button', {name: /^Codex on ci-runner/})});
    await expect(row.locator('.acting-note')).toHaveText('Service account for Lea Park');
    await expect(card.locator('.acting-note')).toHaveCount(1);
    await expectAccessible(page);
    expect(consoleErrors).toEqual([]);
  });

  test('offers Connect in your chats to a member with no agent yet, and opens its steps', async ({page, world, consoleErrors}) => {
    // Omar, an admin, has run only his own baton commands on omar-mbp: no agent acts for him.
    await world('full', 'omar');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    await expect(page.getByRole('region', {name: 'People'})).toBeVisible();
    await expect(page.getByRole('region', {name: 'Needs you'})).toHaveCount(0);
    const banner = page.locator('bt-banner').filter({hasText: 'You have no agent in EU fee launch yet'});
    await expect(banner).toContainText('Connect Claude in your chats to see who works here and take your part of the work from a chat or Cowork. Nothing to install.');
    await expectAccessible(page);
    await banner.getByRole('link', {name: 'Connect in your chats'}).click();
    await expect(page).toHaveURL(/\/my-agents\?connect=chats$/);
    const sheet = page.getByRole('dialog', {name: 'Connect an agent'});
    await expect(sheet).toBeVisible();
    await expect(sheet.locator('bt-command code')).toHaveText([/\/mcp$/, /\/mcp\/all$/]);
    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    await expect(page).toHaveURL(/\/my-agents$/);
    expect(consoleErrors).toEqual([]);
  });

  test('opens a claim’s details in its popover and a session in a sheet beside the board', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const people = page.getByRole('region', {name: 'People'});
    await people.getByRole('button', {name: /^Dataset: sales\.orders, dataset, exclusive/}).click();
    const pop = page.getByRole('dialog', {name: 'Dataset: sales.orders'});
    await expect(pop).toBeVisible();
    await expect(pop.getByRole('definition').nth(1)).toHaveText('Ben Okafor, with Codex on ben-xps');
    await page.keyboard.press('Escape');
    await expect(pop).toBeHidden();
    await people.getByRole('button', {name: /^Codex on ben-xps/}).click();
    const sheet = page.getByRole('dialog', {name: 'Codex on ben-xps'});
    await expect(sheet).toBeVisible();
    await expect(page).toHaveURL(/session=ses_ben_volumes/);
    await expect(sheet.getByRole('definition').filter({hasText: 'acme-analytics'})).toHaveText('acme-analytics › sales.orders');
    if (!isMobile) await expect(page.locator('main')).toHaveCSS('margin-right', '440px');
    await sheet.getByRole('button', {name: 'Close'}).click();
    await expect(sheet).toBeHidden();
  });

  // AC-73: Lea sees Ana's coding session with her agent, device, project, branch, step, latest status block and claims
  test('shows a live coding session’s person, agent, device, project, branch, step, status block and claims', async ({page, world, consoleErrors}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/payments/live');
    await expect(page.locator('.page-head .context')).toHaveText('4 people and 6 agents in Payments');
    const ana = page.getByRole('region', {name: 'People'}).locator('article').filter({has: page.locator('header h3', {hasText: 'Ana Ruiz'})});
    const row = ana.locator('.row-item[data-session="ses_ana_cc"]');
    await expect(row.getByRole('img', {name: 'Claude Code, working for Ana Ruiz'})).toBeVisible();
    await expect(row.getByRole('button', {name: 'Claude Code on ana-mbp', exact: true})).toBeVisible();
    await expect(row.locator('.c-place')).toContainText('acme/payments');
    await expect(row.locator('.c-place')).toContainText('feat/refunds');
    await expect(row.locator('.c-doing')).toHaveText('Write tests, step 3 of 5');
    const pills = row.locator('bt-claim-pill button.pill');
    await expect(pills).toHaveCount(2);
    await expect(pills.nth(0)).toHaveAccessibleName('src/api/**, in acme/payments, exclusive, held by Ana Ruiz, until 10:52, 1 waiting');
    await expect(pills.nth(1)).toHaveAccessibleName(/^docs\/refunds\.md, in acme\/payments, intent, held by Ana Ruiz/);
    await row.getByRole('button', {name: 'Claude Code on ana-mbp', exact: true}).click();
    const sheet = page.getByRole('dialog', {name: 'Claude Code on ana-mbp'});
    await expect(sheet.getByRole('region', {name: 'Latest status'})).toContainText(
      '**Done:** split the refund handler into three services **Check:** ✓ 48 tests pass **Next:** tests for partial refunds',
    );
    await expect(sheet.getByRole('definition').filter({hasText: 'feat/refunds'})).toHaveText('acme/payments › feat/refunds');
    expect(consoleErrors).toEqual([]);
  });

  // AC-469: a sub-agent's work is a lane of its host session: Live lists one session for Ana with the lane under it.
  test('lists a sub-agent on a line under its one session, opens the sheet on it, and counts no agent for it (AC-469)', async ({page, world, consoleErrors, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/payments/live');
    await expect(page.locator('.page-head .context')).toHaveText('4 people and 6 agents in Payments');
    const ana = page.getByRole('region', {name: 'People'}).locator('article').filter({has: page.locator('header h3', {hasText: 'Ana Ruiz'})});
    await expect(ana.getByRole('button', {name: 'Claude Code on ana-mbp', exact: true})).toHaveCount(1);
    const lines = ana.getByRole('list', {name: 'Sub-agents of Claude Code'});
    const line = lines.getByRole('button', {name: /^test writer ?, a sub-agent of Ana Ruiz’s Claude Code on ana-mbp: (Same place ?, )?Step 3 of 5 ?, since \d\d:\d\d$/});
    await expect(line).toBeVisible();
    // A phone shows a sub-agent's scope after its Doing, and nothing for the same place.
    if (isMobile) await expect(line.locator('.sub-place')).toBeHidden();
    else await expect(line.locator('.sub-place')).toContainText('Same place');
    await expect(line.locator('.sub-doing')).toContainText('Step 3 of 5');
    // Lea's session runs five live sub-agents: the one on a step, then the newest, three at most.
    const lea = page.getByRole('region', {name: 'People'}).locator('article').filter({has: page.locator('header h3', {hasText: 'Lea Park'})});
    const leaLines = lea.getByRole('list', {name: 'Sub-agents of Claude Code'}).locator('.sub-agent .sub-who .trunc');
    await expect(leaLines).toHaveText([/^export pager,/, /^rounding checker,/, /^Review the ledger export paging plan against the refunds API contract and list every gap,/]);
    await line.click();
    const sheet = page.getByRole('dialog', {name: 'Claude Code on ana-mbp'});
    const subAgents = sheet.getByRole('region', {name: 'Sub-agents'});
    await expect(subAgents.locator('[data-lane]')).toHaveCount(1);
    await expect(subAgents.locator('[data-lane]').first()).toBeFocused();
    await expect(subAgents).toContainText('test writer');
    await expect(subAgents).not.toContainText('stp_');
    // The session's run reads its progress line as the server writes it, the same run its sub-agent's step is in.
    await expect(sheet.getByRole('definition').filter({hasText: / steps/})).toHaveText('2 of 5 steps · now 3. Write tests');
    await page.keyboard.press('Escape');
    await lea.getByRole('button', {name: 'and 2 more sub-agents'}).click();
    const leaSheet = page.getByRole('dialog', {name: 'Claude Code on lea-mbp'});
    await expect(leaSheet.getByRole('heading', {name: 'Sub-agents'})).toBeFocused();
    await expect(leaSheet.getByRole('region', {name: 'Sub-agents'}).locator('li.ended')).toHaveText(/schema reader\s*Finished at \d\d:\d\d/);
    await expect(leaSheet.getByRole('definition').filter({hasText: / steps/})).toHaveText('1 of 4 steps · now 2. Page the ledger export');
    expect(consoleErrors).toEqual([]);
  });

  test('moves between session rows with the arrow keys', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const rows = page.getByRole('region', {name: 'People'}).locator('.row-link');
    await rows.first().focus();
    await page.keyboard.press('ArrowDown');
    await expect(rows.nth(1)).toBeFocused();
    await page.keyboard.press('End');
    await expect(rows.last()).toBeFocused();
  });

  test('updates in place when the live stream says a session changed', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    // The connection status, never Live, which names the module (D264).
    await expect(page.locator('.top .live')).toHaveText('Up to date');
    await page.request.post(`${FIXTURE}/__fixture/reset`, {data: {scenario: 'empty', reader: 'lea'}});
    await emitLive(page, 'session.ended', 'session:ses_ana_claude', 'prj_eu_fee_launch');
    await expect(page.locator('.page-head .context')).toHaveText('No one is working in EU fee launch right now');
    await expect(page.getByRole('heading', {name: 'How sessions get here'})).toBeVisible();
  });

  test('offers Connect in your chats once on an empty Live, as its one amber action', async ({page, world}) => {
    await world('empty', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    await expect(page.getByRole('heading', {name: 'How sessions get here'})).toBeVisible();
    await expect(page.locator('bt-banner').filter({hasText: 'yet'})).toContainText('Connect Claude in your chats');
    const connect = page.getByRole('main').getByRole('link', {name: 'Connect in your chats'});
    await expect(connect).toHaveCount(1);
    await expect(connect).toHaveClass(/primary/);
  });

  test('loads in the people cards’ skeleton, with no headings in it', async ({page, world}) => {
    await world('slow', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const skeleton = page.locator('section.sessions[aria-busy="true"]');
    await expect(skeleton.locator('article.person')).toHaveCount(2);
    // A loading state has no headings (console.md, the states): the context line's status is its one announcement.
    await expect(skeleton.locator('h1, h2, h3, h4, h5, h6, [role="heading"]')).toHaveCount(0);
    // A card's name line stands in the skeleton tone, with no word to read.
    const title = skeleton.locator('article.person .title').first();
    await expect(title).toHaveCSS('color', 'rgba(0, 0, 0, 0)');
    // As long as its words, never the card's width.
    expect((await title.boundingBox())!.width).toBeLessThan(200);
    await expect(page.locator('main h1')).toHaveText('Live');
  });

  test('shows the inbox count in the sidebar from 760 px, and in the header only on a phone (D845)', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const inHeader = page.getByRole('banner').getByRole('link', {name: /^Inbox/});
    if (isMobile) {
      await expect(inHeader).toHaveAccessibleName('Inbox, 12 waiting');
      await expect(inHeader).toBeVisible();
    } else {
      // The count has loaded: the sidebar shows it, and the header has no Inbox button beside it.
      await expect(page.getByRole('navigation', {name: 'Main'}).first().getByRole('link', {name: /^Inbox/})).toContainText('12');
      await expect(inHeader).toBeHidden();
    }
  });

  test('offers one Search or jump to in the header at every width', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/inbox');
    const search = page.getByRole('banner').getByRole('button', {name: 'Search or jump to'});
    await expect(search.filter({visible: true})).toHaveCount(1);
    // The field on a wide screen, the icon on a phone.
    await expect(search.filter({visible: true})).toHaveClass(isMobile ? /find-icon/ : /\bfind\b/);
  });

  test('keeps the header’s person menu where every other page has it', async ({page, world}) => {
    await world('full', 'lea');
    await signIn(page, '/inbox');
    const person = page.locator('header.top button.person');
    const onInbox = await person.boundingBox();
    await page.goto('/projects/acme/eu-fee-launch/live');
    await expect(page.getByRole('region', {name: 'People'})).toBeVisible();
    // Live's people cards are .person too: their styles must not reach the header's button.
    expect(await person.boundingBox()).toEqual(onInbox);
  });

  test('says what to do when Live cannot load', async ({page, world}) => {
    await world('error', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    await expect(page.getByRole('alert')).toContainText('baton could not load Live');
    await expect(page.getByRole('alert')).toContainText('Your agents keep working. Live tries again in 10 seconds.');
    await world('empty', 'lea');
    await page.getByRole('button', {name: 'Retry now'}).click();
    await expect(page.getByRole('heading', {name: 'How sessions get here'})).toBeVisible();
  });

  test('lists every project in All projects, with who works now and the first wait, and opens one', async ({page, world, isMobile}) => {
    // The sidebar's place block names the place; on a phone it is in the menu sheet, closed again with Escape.
    const expectPlace = async (name: string) => {
      if (isMobile) await page.getByRole('button', {name: 'Open the menu'}).click();
      const menu = isMobile ? page.getByRole('dialog', {name: 'Menu'}) : page.getByRole('navigation', {name: 'Main'}).first();
      await expect(menu.getByRole('region', {name})).toBeVisible();
      if (isMobile) {
        await page.keyboard.press('Escape');
        await expect(menu).toBeHidden();
      }
    };
    await world('full', 'lea');
    await signIn(page, '/live');
    await expectPlace('All projects');
    await expect(page.locator('.page-head .trail')).toHaveText('All projects');
    await expect(page.locator('.page-head .context')).toHaveText(/^\d of \d projects have people working now/);
    await expect(page.getByRole('navigation', {name: 'Views of now'})).toHaveCount(0);
    await page.locator('.all-live').getByRole('link', {name: 'EU fee launch'}).click();
    await expect(page).toHaveURL(/\/projects\/acme\/eu-fee-launch\/live$/);
    await expectPlace('Project EU fee launch');
  });

  // AC-235 (in part: journal position, sessions and claims): the past moment shows its banner and no action that waits on you
  test('shows a past moment with the time control, and nothing can be changed', async ({page, world, isMobile}) => {
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const control = page.getByRole('button', {name: 'Show a past moment, now showing the present'});
    await control.click();
    const panel = page.getByRole('dialog', {name: 'Show a past moment'});
    await expect(panel).toBeVisible();
    // The quick picks sit under their label, every line of them starting at its edge.
    const quick = panel.getByRole('group', {name: 'Quick picks'});
    const label = (await quick.locator('.muted').boundingBox())!;
    const starts = await quick.getByRole('button').evaluateAll((buttons) => {
      const boxes = buttons.map((one) => one.getBoundingClientRect());
      return boxes.filter((box, index) => index === 0 || box.top > boxes[index - 1].top + 1).map((box) => Math.round(box.left));
    });
    expect(starts.every((left) => Math.abs(left - Math.round(label.x)) <= 1)).toBe(true);
    await panel.getByRole('button', {name: 'Yesterday at 17:00'}).click();
    await expect(page).toHaveURL(/as_of=/);
    const banner = page.getByRole('region', {name: 'Past moment'});
    if (isMobile) {
      // A phone keeps one 48 px line in view: the moment and Back to now, a 44 px target. Why, and Pick another
      // moment, open the page and scroll with it.
      await expect(banner).toHaveText(/^As of .+\.\s*Back to now$/, {useInnerText: true});
      expect((await banner.boundingBox())!.height).toBeLessThanOrEqual(48);
      expect((await banner.getByRole('button', {name: 'Back to now'}).boundingBox())!.height).toBeGreaterThanOrEqual(44);
      const more = page.locator('main .asof-more');
      await expect(more).toContainText('nothing here can be changed');
      // It continues the banner: right under the line, as wide as the screen, on the banner's ground.
      const line = (await banner.boundingBox())!;
      const part = (await more.boundingBox())!;
      expect(Math.abs(part.y - (line.y + line.height))).toBeLessThanOrEqual(1);
      expect([part.x, part.width]).toEqual([0, page.viewportSize()!.width]);
      expect(await more.evaluate((element) => getComputedStyle(element).backgroundColor)).toBe(await banner.evaluate((element) => getComputedStyle(element).backgroundColor));
      await expect(more.getByRole('button', {name: 'Pick another moment'})).toBeVisible();
      await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
      await expect(more).not.toBeInViewport();
      await expect(banner).toBeInViewport({ratio: 1});
    } else {
      await expect(banner).toContainText('nothing here can be changed');
      await expect(banner.getByRole('button', {name: 'Pick another moment'})).toBeVisible();
    }
    await expect(page.getByRole('region', {name: 'Needs you'})).toHaveCount(0);
    await page.getByRole('region', {name: 'Past moment'}).getByRole('button', {name: 'Back to now'}).click();
    await expect(page).not.toHaveURL(/as_of=/);
    await expect(page.getByRole('heading', {level: 1, name: 'Live'})).toBeFocused();
  });

  test('keeps the header inside a phone screen while the inbox count shows', async ({page, world}, info) => {
    test.skip(info.project.name !== 'phone', 'The header changes below 760 px.');
    await world('full', 'lea');
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const header = page.getByRole('banner');
    await expect(header.getByRole('link', {name: /^Inbox, \d+ waiting$/})).toBeInViewport({ratio: 1});
    await expect(header.getByRole('button', {name: 'Lea Park, person menu'})).toBeInViewport({ratio: 1});
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()?.width);
  });

  test('keeps a place too long for its cell inside a phone screen', async ({page, world, consoleErrors}, info) => {
    test.skip(info.project.name !== 'phone', 'Only a phone’s Working in cell is narrower than a long address.');
    await world('full', 'lea');
    // A source with a long registered name: wider than the cell at 390 px. (An address reads as its last part.)
    await page.route('**/v1/reports/who*', async (route) => {
      const response = await route.fetch();
      const report = (await response.json()) as {sessions: {session: {id: string; place: {source: {name: string}; part: unknown} | null}}[]};
      const cara = report.sessions.find((row) => row.session.id === 'ses_cara_caps')!.session;
      cara.place = {...cara.place!, source: {...cara.place!.source, name: 'acme fee engine, the EU launch fork of the pricing rules'}, part: {kind: 'folder', label: 'tests/caps/'}};
      await route.fulfill({response, json: report});
    });
    await signIn(page, '/projects/acme/eu-fee-launch/live');
    const row = page.getByRole('region', {name: 'People'}).locator('.row-item').filter({hasText: 'acme fee engine, the EU launch fork of the pricing rules'});
    await expect(row).toHaveCount(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(page.viewportSize()?.width);
    expect(consoleErrors).toEqual([]);
  });
});
