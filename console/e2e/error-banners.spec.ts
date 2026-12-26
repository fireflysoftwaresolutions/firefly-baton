import type {Page} from '@playwright/test';
import {expect, realServer, signIn, test} from './support.ts';

/**
 * A page whose read fails shows one danger banner, and its action has one name on every page: Try again. A failure
 * inside one part of a page (a section, a tab, a row's claims) keeps Retry, in place, and is not listed here.
 * Pages the fixture's error world fails are opened in it; the others fail their one read in the browser.
 */
interface Row {
  page: string;
  path: string;
  heading: string;
  fails?: string;
}

const ROWS: Row[] = [
  {page: 'the work board', path: '/projects/acme/eu-fee-launch/work', heading: 'baton could not load the work board'},
  {page: 'the work list', path: '/projects/acme/eu-fee-launch/work/list', heading: 'baton could not load the work list'},
  {page: 'the plans', path: '/projects/acme/eu-fee-launch/work/plans', heading: 'baton could not load the plans'},
  {page: 'a project’s overview', path: '/projects/acme/eu-fee-launch', heading: 'baton could not load EU fee launch'},
  {page: 'your data', path: '/my-data', heading: 'baton could not load your data requests'},
  {page: 'Work types', path: '/org/work-types', heading: 'baton could not load types and playbooks'},
  {page: 'Sign-in', path: '/org/sign-in', heading: 'baton could not load the sign-in settings'},
  {page: 'a work item', path: '/items/T-ihu5cyodam75', heading: 'baton could not load this item'},
  {page: 'a plan', path: '/plans/P-ii8hmdz02jjq', heading: 'baton could not load this plan', fails: '/v1/plans/P-ii8hmdz02jjq'},
  {page: 'People', path: '/org/people', heading: 'baton could not load the members', fails: '/v1/members'},
  {page: 'Teams', path: '/org/teams', heading: 'baton could not load the teams', fails: '/v1/teams'},
  {page: 'Devices', path: '/org/devices', heading: 'baton could not load your devices', fails: '/v1/devices'},
  {page: 'My agents', path: '/my-agents', heading: 'baton could not load your agents', fails: '/v1/agents'},
  {page: 'Claim rules', path: '/projects/acme/eu-fee-launch/settings/claim-rules', heading: 'baton could not load the policy', fails: '/v1/projects/prj_eu_fee_launch/policy'},
  {page: 'Milestones', path: '/projects/acme/eu-fee-launch/work/milestones', heading: 'baton could not load the milestones of EU fee launch', fails: '/v1/projects/prj_eu_fee_launch/milestones'},
  {page: 'a project’s members', path: '/projects/acme/eu-fee-launch/settings/members', heading: 'baton could not load who works in EU fee launch', fails: '/v1/projects/prj_eu_fee_launch/grants'},
  {page: 'a project’s sources', path: '/projects/acme/eu-fee-launch/settings/sources', heading: 'baton could not load the sources of EU fee launch', fails: '/v1/projects/prj_eu_fee_launch/sources'},
];

/** Answers the one read a page depends on with 503, as a server that is down for a moment would. */
async function failRead(page: Page, pathname: string): Promise<void> {
  await page.route(
    (url) => url.pathname === pathname,
    (route) =>
      route.request().method() === 'GET'
        ? route.fulfill({status: 503, contentType: 'application/problem+json', body: JSON.stringify({type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 503})})
        : route.fallback(),
  );
}

test.describe('A page that cannot load', () => {
  test.skip(realServer, 'Fails reads on the fixture world only.');

  test('offers Copy details when the read fails with an error the console has no sentence for, and copies only what an admin needs', async ({page, world, context}) => {
    await world('full', 'lea');
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    // As baton's server answers an unexpected error: unavailable with status 500, the request id in instance.
    await page.route(
      (url) => url.pathname === '/v1/members',
      (route) =>
        route.request().method() === 'GET'
          ? route.fulfill({
              status: 500,
              contentType: 'application/problem+json',
              body: JSON.stringify({type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500, detail: 'Something failed on the server; the request id names it.', instance: 'req-9d41b7e02c6a5f13', slug: 'unavailable'}),
            })
          : route.fallback(),
    );
    await signIn(page, '/org/people');
    const banner = page.getByRole('alert').filter({hasText: 'baton could not load the members'});
    await expect(banner.getByRole('button', {name: 'Try again', exact: true})).toBeVisible();
    await banner.getByRole('button', {name: 'Copy details'}).click();
    await expect(banner.getByRole('button', {name: 'Copied'})).toBeVisible();
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    expect(copied).toMatch(/^type: unavailable\nstatus: 500\ntime: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z\nrequest: req-9d41b7e02c6a5f13$/);
  });

  test('offers no Copy details when the console has its own words for the failure', async ({page, world}) => {
    await world('full', 'lea');
    await failRead(page, '/v1/members');
    await signIn(page, '/org/people');
    const banner = page.getByRole('alert').filter({hasText: 'baton could not load the members'});
    await expect(banner.getByRole('button', {name: 'Try again', exact: true})).toBeVisible();
    await expect(banner.getByRole('button', {name: 'Copy details'})).toHaveCount(0);
  });

  for (const row of ROWS) {
    test(`offers Try again on ${row.page}, never Retry`, async ({page, world}) => {
      await world(row.fails ? 'full' : 'error', 'lea');
      if (row.fails) await failRead(page, row.fails);
      await signIn(page, row.path);
      const banner = page.getByRole('alert').filter({hasText: row.heading});
      await expect(banner).toBeVisible();
      await expect(banner.getByRole('button', {name: 'Try again', exact: true})).toBeVisible();
      await expect(banner.getByRole('button', {name: /^Retry/})).toHaveCount(0);
    });
  }
});
