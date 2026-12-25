import {TestBed} from '@angular/core/testing';
import type {Type} from '@angular/core';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {Projects} from '../core/projects';
import {ConsoleSession} from '../core/session';
import {HistoryPage} from '../pages/history/history';
import {InUsePage} from '../pages/in-use/in-use';
import {LivePage} from '../pages/live/live';
import {WorkPage} from '../pages/work/work';
import {PolicyPage} from '../pages/policy/policy';
import {ProjectMembersPage} from '../pages/project/members';
import {ProjectMilestonesPage} from '../pages/project/milestones';
import {ProjectSettingsPage} from '../pages/project/settings';
import {ProjectSourcesPage} from '../pages/project/sources';
import {answer, consoleProviders, http, me, project} from '../../testing/console-testing';

// A project address the reader cannot use (a typo, a renamed project, a team-only project they are not in) must not
// show the organization's data under that name: once the project list has loaded without the key, each module says
// so and sends no read without a project.
const reads: string[] = [];

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true)) {
      reads.push(request.request.urlWithParams);
      request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function open(page: Type<unknown>, listFails = false) {
  reads.length = 0;
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('admin'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  const list = http().expectOne((request) => request.url === '/v1/projects');
  if (listFails) list.flush({type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 503}, {status: 503, statusText: 'Unavailable'});
  else list.flush({items: [project('acme/payments', 'Payments')], next_cursor: null});
  await loading;
  const fixture = TestBed.createComponent(page);
  fixture.componentRef.setInput('org', 'acme');
  fixture.componentRef.setInput('project', 'nope');
  await settle(fixture);
  return fixture.nativeElement as HTMLElement;
}

/** Reads that would answer for the whole organization when sent without a project. */
const organizationWide = () => reads.filter((url) => /^\/v1\/(reports\/who|presence|results|board|claims|items|projects\/[^/]+\/(claims-map|sources))/.test(url));

describe('A project address the reader cannot use', () => {
  it('Live says the project is not one they can see, and reads no organization-wide sessions', async () => {
    const element = await open(LivePage);
    expect(visibleText(element.querySelector('.unavailable h2'))).toBe('This project is not one you can see');
    expect(organizationWide()).toEqual([]);
    await expectNoAxeViolations(element);
  });

  it('History says so, and reads no organization-wide results', async () => {
    const element = await open(HistoryPage);
    expect(visibleText(element.querySelector('.unavailable h2'))).toBe('This project is not one you can see');
    expect(organizationWide()).toEqual([]);
  });

  it('Work says so, and reads no organization-wide board', async () => {
    const element = await open(WorkPage);
    expect(visibleText(element.querySelector('.unavailable h2'))).toBe('This project is not one you can see');
    expect(organizationWide()).toEqual([]);
  });

  it('In use says so instead of waiting forever', async () => {
    const element = await open(InUsePage);
    expect(visibleText(element.querySelector('.unavailable h2'))).toBe('This project is not one you can see');
    expect(element.querySelector('[aria-busy="true"]')).toBeNull();
    expect(organizationWide()).toEqual([]);
  });

  it('says the project list did not load, with Try again, when it fails', async () => {
    const element = await open(LivePage, true);
    expect(visibleText(element.querySelector('.unavailable bt-banner'))).toContain('baton could not load your projects');
    expect(visibleText(element.querySelector('.unavailable bt-banner button'))).toBe('Try again');
    expect(organizationWide()).toEqual([]);
  });

  // The project pages read only once the list has the project: without this, they wait forever under a busy header.
  for (const [name, page] of [
    ['Milestones', ProjectMilestonesPage],
    ['Project settings, General', ProjectSettingsPage],
    ['Project settings, Members', ProjectMembersPage],
    ['Project settings, Sources', ProjectSourcesPage],
    ['Project settings, Claim rules', PolicyPage],
  ] as const) {
    it(`${name} says so instead of waiting forever`, async () => {
      const element = await open(page);
      expect(visibleText(element.querySelector('.unavailable h2'))).toBe('This project is not one you can see');
      expect(visibleText(element.querySelector('.page-head .context'))).toBe('No project acme/nope that you can see');
      expect(element.querySelector('[aria-busy="true"]')).toBeNull();
      expect(element.querySelector('.page-head .context[role="status"]')).toBeNull();
    });
  }

  it('a project settings page says the project list did not load when it fails', async () => {
    const element = await open(ProjectSourcesPage, true);
    expect(visibleText(element.querySelector('.unavailable bt-banner'))).toContain('baton could not load your projects');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('baton could not load your projects');
    expect(element.querySelector('[aria-busy="true"]')).toBeNull();
  });
});
