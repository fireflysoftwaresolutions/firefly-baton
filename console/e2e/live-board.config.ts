import {defineConfig, devices} from '@playwright/test';

// The live board's flows in the mock host (live-board.spec.ts), at a chat column's width and a phone's. They need
// the board's build (npm run build:board) and no server: the host and the board are served through page.route.
// The setup refuses a build that is missing or older than its sources, so the flows never test stale code.
export default defineConfig({
  testDir: '.',
  testMatch: 'live-board.spec.ts',
  globalSetup: './live-board-setup.ts',
  outputDir: '../test-results/live-board',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  timeout: 30_000,
  expect: {timeout: 8_000},
  use: {trace: 'retain-on-failure', timezoneId: 'Europe/Madrid', locale: 'en-US'},
  projects: [
    {name: 'chat column', use: {...devices['Desktop Chrome'], viewport: {width: 720, height: 900}}},
    {name: 'phone', use: {...devices['Desktop Chrome'], viewport: {width: 390, height: 844}, hasTouch: true}},
  ],
});
