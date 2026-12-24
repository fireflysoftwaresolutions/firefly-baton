import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {expect, test as base, type Page} from '@playwright/test';
import type {Person} from './fixtures/world.ts';
import type {Scenario} from './fixtures/server.ts';

const require = createRequire(import.meta.url);
/** The fixture server of this run. */
export const FIXTURE = `http://127.0.0.1:${process.env['BATON_FIXTURE_PORT'] ?? '4281'}`;
/** True when the flows run against a real baton server (BATON_E2E_BASE_URL); the fixture scenarios do not apply. */
export const realServer = !!process.env['BATON_E2E_BASE_URL'];

/** The demo world's people on the real server: each person's Keycloak username and password (BATON_E2E_PEOPLE). */
const people: Partial<Record<Person, {username: string; password: string}>> = realServer && process.env['BATON_E2E_PEOPLE'] ? JSON.parse(readFileSync(process.env['BATON_E2E_PEOPLE'], 'utf8')) : {};
/** Who the next sign-in is, as the test's world() named them; Lea unless a test reads as someone else. */
let reader: Person = 'lea';

interface ConsoleFixtures {
  /** Console errors of the page; a test fails when one appears that it did not expect. */
  consoleErrors: string[];
  /** Resets the fixture world to a scenario, seen by a reader. */
  world: (scenario?: Scenario, reader?: Person) => Promise<void>;
}

export const test = base.extend<ConsoleFixtures>({
  consoleErrors: async ({page}, use) => {
    const errors: string[] = [];
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    page.on('pageerror', (error) => errors.push(error.message));
    await use(errors);
    // A signed-out page asks GET /v1/me and is answered 401 by contract; the browser logs that request.
    const unexpected = errors.filter((text) => !/401 \(Unauthorized\)/.test(text));
    expect(unexpected, 'console errors').toEqual([]);
  },
  world: async ({request}, use) => {
    reader = 'lea';
    await use(async (scenario = 'full', person = 'lea') => {
      reader = person;
      if (realServer) {
        // The real server holds the demo world, the fixture's full moment; the other scenarios exist only there.
        test.skip(scenario !== 'full', `The ${scenario} scenario exists only on the fixture server.`);
        return;
      }
      const answer = await request.post(`${FIXTURE}/__fixture/reset`, {data: {scenario, reader: person}});
      expect(answer.ok()).toBe(true);
    });
  },
});

export {expect};

/**
 * Signs in through the BFF's /auth/login and lands on `path`. On the real server the provider is Keycloak, whose
 * login form the reader of the test's world fills in; the fixture server signs its reader in at once.
 */
export async function signIn(page: Page, path = '/inbox'): Promise<void> {
  await page.goto(`/auth/login?return_to=${encodeURIComponent(path)}`);
  // A browser already signed in at the provider comes straight back; one that is not lands on its login form.
  if (realServer && (await page.locator('#kc-login').count())) {
    const account = people[reader];
    if (!account) throw new Error(`BATON_E2E_PEOPLE holds no account for ${reader}`);
    await page.locator('#username').fill(account.username);
    await page.locator('#password').fill(account.password);
    await page.locator('#kc-login').click();
  }
  await page.waitForURL((url) => url.pathname === path.split('?')[0]);
}

/** Sends one live event through the fixture server's stream. */
export async function emitLive(page: Page, type: string, subject = '', project: string | null = null): Promise<void> {
  if (realServer) return;
  await page.request.post(`${FIXTURE}/__fixture/emit`, {data: {type, subject, project}});
}

/**
 * Waits until no finite CSS transition or animation runs. A control revealed on hover or focus fades in over 150 ms
 * and a sheet slides in over 200 ms; axe measures the contrast of whatever opacity it finds, so a check during the
 * fade reports text that is never shown that way at rest. Endless animations (a live dot's pulse) never settle and
 * are not waited for.
 */
export async function settled(page: Page): Promise<void> {
  await page.waitForFunction(() =>
    document.getAnimations().every((animation) => animation.playState !== 'running' || animation.effect?.getComputedTiming().iterations === Infinity),
  );
}

/**
 * Loads axe-core into the page. Through the DevTools protocol, not a script tag: the real server's Content Security
 * Policy admits only the console's own scripts and Trusted Types, so a tag would be refused, and the flows keep the
 * policy on to see what it refuses.
 */
export async function injectAxe(page: Page): Promise<void> {
  axeSource ??= readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8');
  await page.evaluate(axeSource);
}
let axeSource: string | undefined;

/** Runs axe-core in the page and fails with the violations it finds (WCAG 2.2 AA rules). */
export async function expectAccessible(page: Page, include?: string): Promise<void> {
  await settled(page);
  await injectAxe(page);
  const violations = await page.evaluate(async (selector) => {
    type Results = {id: string; nodes: {target: string[]; any: {data?: {messageKey?: string} | null}[]}[]}[];
    const axe = (window as unknown as {axe: {run: (context: unknown, options: unknown) => Promise<{violations: Results; incomplete: Results}>}}).axe;
    const result = await axe.run(selector ? {include: [selector]} : document, {runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']}});
    // Text over a gradient is contrast axe cannot check, which would hide a real failure: the console paints none.
    const unchecked = result.incomplete
      .filter((rule) => rule.id === 'color-contrast')
      .flatMap((rule) => rule.nodes.filter((node) => node.any.some((check) => check.data?.messageKey === 'bgGradient')))
      .map((node) => `color-contrast not checked over a gradient at ${node.target.join(' ')}`);
    return [...result.violations.flatMap((violation) => violation.nodes.map((node) => `${violation.id} at ${node.target.join(' ')}`)), ...unchecked];
  }, include ?? null);
  expect(violations).toEqual([]);
}
