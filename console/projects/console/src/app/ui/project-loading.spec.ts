import {TestBed} from '@angular/core/testing';
import type {Type} from '@angular/core';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {Projects} from '../core/projects';
import {ConsoleSession} from '../core/session';
import {HistoryPage} from '../pages/history/history';
import {InUsePage} from '../pages/in-use/in-use';
import {ItemsPage} from '../pages/items/items';
import {LessonsPage} from '../pages/lessons/lessons';
import {LivePage} from '../pages/live/live';
import {PlansPage} from '../pages/plans/plans';
import {PolicyPage} from '../pages/policy/policy';
import {ProjectMembersPage} from '../pages/project/members';
import {WorkPage} from '../pages/work/work';
import {answer, consoleProviders, me, project} from '../../testing/console-testing';

// Until the project list answers, a project page knows its address (acme/eu-fee-launch) but not its name: the trail
// draws the name as a bar in the skeleton tone and the page says what it loads without a name, so nobody reads the
// address word eu-fee-launch as if it were the project's name. The name takes the bar's place once the list loads.
async function open(page: Type<unknown>) {
  localStorage.removeItem('baton.place-names');
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('admin'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const list = projects.load();
  const fixture = TestBed.createComponent(page);
  fixture.componentRef.setInput('org', 'acme');
  fixture.componentRef.setInput('project', 'eu-fee-launch');
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const loaded = async () => {
    answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch')], next_cursor: null});
    await list;
    await fixture.whenStable();
  };
  return {element, loaded};
}

describe('A project page while the project list loads', () => {
  for (const [name, page, says] of [
    ['Live', LivePage, 'Loading who works here…'],
    ['In use', InUsePage, 'Loading what is in use here…'],
    ['History', HistoryPage, 'Loading this project’s history…'],
    ['Work', WorkPage, null],
    ['Work, List', ItemsPage, null],
    ['Work, Plans', PlansPage, null],
    ['Project settings, Members', ProjectMembersPage, null],
    ['Project settings, Claim rules', PolicyPage, null],
    ['Project settings, Agent lessons', LessonsPage, null],
  ] as const) {
    it(`${name} draws the name as a bar, never the address word, then the name`, async () => {
      const {element, loaded} = await open(page);
      expect(visibleText(element)).not.toContain('eu-fee-launch');
      expect(element.querySelector('.page-head .trail .skel')).not.toBeNull();
      if (says) expect(visibleText(element.querySelector('.page-head .context'))).toBe(says);
      await loaded();
      expect(element.querySelector('.page-head .trail .skel')).toBeNull();
      expect(visibleText(element.querySelector('.page-head .trail a'))).toBe('EU fee launch');
    });
  }

  it('passes the automated accessibility checks while the name loads', async () => {
    const {element} = await open(LivePage);
    await expectNoAxeViolations(element);
  });
});
