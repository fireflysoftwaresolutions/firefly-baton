import {Component, signal, type Provider} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {page} from 'vitest/browser';
import {ICON_TABLE, LiveAnnouncer, type IconTable} from 'baton-ui/core';
import {ICONS} from '../../../../baton-ui/src/brand/icons';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {App} from '../app';
import {signedIn} from '../app.routes';
import {answer, consoleProviders, me, meta, project} from '../../testing/console-testing';
import {Shell} from './shell';

@Component({template: `<h1>Live</h1>`})
class PageStub {}

const LIVE = '/projects/acme/eu-fee-launch/live';

/** The console as it starts: the app, the sign-in check on the shell's route, and one page under it. */
async function start(url: string, providers: Provider[] = []) {
  TestBed.configureTestingModule({
    providers: [
      ...consoleProviders([
      {path: 'sign-in', component: PageStub},
      {
        path: '',
        component: Shell,
        canActivate: [signedIn],
        children: [
          {path: 'projects/:org/:project/live', component: PageStub},
          {path: 'inbox', component: PageStub},
        ],
      },
      ]),
      ...providers,
    ],
  });
  const fixture = TestBed.createComponent(App);
  void TestBed.inject(Router).navigateByUrl(url);
  // Not whenStable: a navigation is a pending task until its guard has its answers, and the test gives them.
  const settle = async () => {
    for (let round = 0; round < 3; round++) {
      await new Promise((resolve) => setTimeout(resolve));
      fixture.detectChanges();
    }
  };
  await settle();
  return {fixture, element: fixture.nativeElement as HTMLElement, settle};
}

/** The rest of what the shell reads once it is there. */
function answerTheShell(): void {
  answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch')], next_cursor: null});
  answer('/v1/inbox', {items: [], next_cursor: null});
}

const box = (element: Element | null) => {
  const {top, left, width, height} = element!.getBoundingClientRect();
  return {top, left, width, height};
};

describe('The shell before the reader is known', () => {
  afterEach(async () => {
    await page.viewport(1440, 900);
    localStorage.clear();
  });

  it('paints the header and the sidebar’s three zones while the sign-in check waits, never an empty page', async () => {
    const {element, settle} = await start(LIVE);
    // GET /v1/meta comes first, then GET /v1/me: the frame shows through both.
    const frame = element.querySelector('bt-shell-frame')!;
    expect(frame).not.toBeNull();
    expect(frame.querySelector('.top .lockup img')).not.toBeNull();
    expect(visibleText(frame.querySelector('.top .find'))).toContain('Search or jump to');
    answer('/v1/meta', meta);
    await settle();
    expect(element.querySelector('bt-shell-frame')).not.toBeNull();
    const side = frame.querySelector('nav.side')!;
    expect([...side.querySelectorAll(':scope > section')].map((zone) => zone.className)).toEqual(['me', 'place']);
    expect(side.querySelector('.side-foot')).not.toBeNull();
    expect(element.querySelector('bt-shell')).toBeNull();
    // It is a picture of what comes: busy, inert and hidden from assistive technology, which hears one status.
    const app = frame.querySelector('.app')!;
    expect(app.hasAttribute('inert')).toBe(true);
    expect(app.getAttribute('aria-hidden')).toBe('true');
    expect(side.getAttribute('aria-busy')).toBe('true');
    expect(TestBed.inject(LiveAnnouncer).message()).toBe('Loading baton…');
    answer('/v1/me', me('member'));
    await settle();
    answerTheShell();
    await settle();
    expect(element.querySelector('bt-shell-frame')).toBeNull();
    expect(element.querySelector('bt-shell .app > nav.side section.place')?.getAttribute('aria-label')).toBe('Project EU fee launch');
  });

  it('draws the sidebar in the skeleton tone, with the place block from the address and no word of it as a name', async () => {
    const {element} = await start(LIVE);
    const side = element.querySelector('bt-shell-frame nav.side')!;
    const place = side.querySelector('section.place')!;
    // A project's five modules, at their real size, their words painted over.
    expect(place.querySelectorAll('.nav-list a').length).toBe(5);
    const label = place.querySelector('.nav-list a .nav-label')!;
    expect(getComputedStyle(label).color).toBe('rgba(0, 0, 0, 0)');
    expect(getComputedStyle(label).backgroundColor).not.toBe('rgba(0, 0, 0, 0)');
    expect(side.querySelector('section.me .nav-list')?.children.length).toBe(3);
    expect(side.textContent).not.toContain('eu-fee-launch');
    expect(box(place.querySelector('.place-switch .name')).width).toBe(112);
  });

  it('takes the place the browser remembers on the reader’s own pages', async () => {
    localStorage.setItem('baton.place', 'org');
    const {element} = await start('/inbox');
    const place = element.querySelector('bt-shell-frame nav.side section.place')!;
    expect(place.getAttribute('data-kind')).toBe('org');
    expect(place.querySelector('.place-tile.org')).not.toBeNull();
  });

  for (const [width, height] of [[1440, 900], [390, 844]]) {
    it(`sits where the shell does at ${width} px, so nothing moves when the shell takes its place`, async () => {
      await page.viewport(width, height);
      const {element, settle} = await start(LIVE);
      answer('/v1/meta', meta);
      await settle();
      const frame = element.querySelector('bt-shell-frame')!;
      // The header's icons too: search, the inbox and the reader's avatar keep their x when the shell comes.
      const header = ['.top', '.top .menu-btn', '.top .lockup', '.top .find', '.top .find-icon', '.top .iconbtn:has(> bt-icon[name="inbox"])', '.top .person', '.top .person .avatar'];
      const side = ['nav.side', 'nav.side section.me', 'nav.side section.place', 'nav.side .place-switch', 'nav.side section.place .nav-list a:last-child', 'nav.side .side-foot'];
      const parts = width > 760 ? [...header, ...side] : header;
      const before = parts.map((part) => box(frame.querySelector(part)));
      answer('/v1/me', me('member'));
      await settle();
      answerTheShell();
      await settle();
      const shell = element.querySelector('bt-shell')!;
      expect(parts.map((part) => box(shell.querySelector(part)))).toEqual(before);
    });
  }

  it('leaves no Loading baton… behind once the shell has taken its place', async () => {
    const {element, settle} = await start(LIVE);
    const announcer = TestBed.inject(LiveAnnouncer);
    answer('/v1/meta', meta);
    await settle();
    expect(announcer.message()).toBe('Loading baton…');
    answer('/v1/me', me('member'));
    await settle();
    answerTheShell();
    await settle();
    expect(element.querySelector('bt-shell-frame')).toBeNull();
    expect(announcer.message()).toBe('');
  });

  it('shows only the header on a phone, as the shell does', async () => {
    await page.viewport(390, 844);
    const {element} = await start(LIVE);
    const frame = element.querySelector('bt-shell-frame')!;
    expect(getComputedStyle(frame.querySelector('nav.side')!).display).toBe('none');
    expect(getComputedStyle(frame.querySelector('.top .menu-btn')!).display).not.toBe('none');
    expect(document.documentElement.scrollWidth).toBe(390);
  });

  it('never paints the shell on the sign-in page, nor after the check finds no reader', async () => {
    const {element, settle} = await start('/sign-in');
    expect(element.querySelector('bt-shell-frame')).toBeNull();
    TestBed.resetTestingModule();
    const signedOut = await start(LIVE);
    answer('/v1/meta', meta);
    await signedOut.settle();
    answer('/v1/me', {type: 'https://baton.firefly.dev/problems/unauthorized', title: 'unauthorized', status: 401}, 401);
    await signedOut.settle();
    await settle();
    expect(TestBed.inject(Router).url).toBe(`/sign-in?return_to=${encodeURIComponent(LIVE)}`);
    expect(signedOut.element.querySelector('bt-shell-frame')).toBeNull();
    expect(signedOut.element.querySelector('bt-shell')).toBeNull();
  });

  it('waits for the icon table before it draws, since an icon drawn before it is a mistake of the screen', async () => {
    const table = signal<IconTable | null>(null);
    const {element, settle} = await start(LIVE, [{provide: ICON_TABLE, useValue: table}]);
    expect(element.querySelector('bt-shell-frame')).not.toBeNull();
    expect(element.querySelector('bt-shell-frame bt-icon')).toBeNull();
    table.set(ICONS);
    await settle();
    expect(element.querySelector('bt-shell-frame .top .find bt-icon')).not.toBeNull();
    expect(element.querySelector('bt-shell-frame nav.side section.place')).not.toBeNull();
  });

  it('passes the automated accessibility checks while it waits', async () => {
    const {element} = await start(LIVE);
    await expectNoAxeViolations(element);
  });
});
