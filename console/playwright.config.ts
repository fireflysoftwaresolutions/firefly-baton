import {execFileSync} from 'node:child_process';
import {defineConfig, devices} from '@playwright/test';

// End-to-end flows of the console. By default against the fixture server (e2e/fixtures/server.ts) through the
// Angular dev server's proxy; with BATON_E2E_BASE_URL against a running baton server and its built console.
// Each run starts its own servers on ports free when it starts, so two runs side by side never share the fixture
// server's data; BATON_E2E_PORT and BATON_FIXTURE_PORT name the ports instead, to reuse servers already running.
// The ports go into the environment, which the test workers inherit.
const external = process.env['BATON_E2E_BASE_URL'];
const consolePort = (process.env['BATON_E2E_PORT'] ??= freePort());
const fixturePort = (process.env['BATON_FIXTURE_PORT'] ??= freePort());

/** A loopback port no process listens on now, found by a short-lived listener the system gives one to. */
function freePort(): string {
  const listen = "const s = require('node:net').createServer().listen(0, '127.0.0.1', () => { process.stdout.write(String(s.address().port)); s.close(); });";
  return execFileSync(process.execPath, ['-e', listen], {encoding: 'utf8'});
}
const baseURL = external ?? `http://127.0.0.1:${consolePort}`;

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.spec.ts',
  // The live board runs in its own mock host, on its own build: npx playwright test -c e2e/live-board.config.ts.
  testIgnore: '**/live-board.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  timeout: 60_000,
  expect: {timeout: 10_000},
  use: {
    baseURL,
    trace: 'retain-on-failure',
    timezoneId: 'Europe/Madrid',
    locale: 'en-US',
  },
  projects: [
    {name: 'desktop', use: {...devices['Desktop Chrome'], viewport: {width: 1440, height: 900}}},
    {name: 'phone', use: {...devices['Pixel 7'], viewport: {width: 390, height: 844}}},
  ],
  webServer: external
    ? undefined
    : [
        {
          // The server imports baton-ui's glob matcher as TypeScript source; the library is not an ES module package.
          command: 'node --disable-warning=MODULE_TYPELESS_PACKAGE_JSON e2e/fixtures/server.ts',
          url: `http://127.0.0.1:${fixturePort}/__fixture/health`,
          reuseExistingServer: true,
          env: {BATON_FIXTURE_PORT: fixturePort},
        },
        {
          command: `npx ng serve console --port ${consolePort}`,
          url: `http://127.0.0.1:${consolePort}/sign-in`,
          reuseExistingServer: true,
          timeout: 180_000,
          env: {BATON_SERVER: `http://127.0.0.1:${fixturePort}`},
        },
      ],
});
