import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {page, userEvent} from 'vitest/browser';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../core/session';
import {Preferences} from '../core/preferences';
import {FakeEventSource, answer, consoleProviders, me, meta, project} from '../../testing/console-testing';
import {Shell} from './shell';

@Component({template: `<h1>Live</h1><input aria-label="A field" />`})
class PageStub {}

const LIVE = '/projects/acme/payments/live';

async function renderShell(role: 'admin' | 'member' = 'admin', url = LIVE, projectsFirst = true) {
  TestBed.configureTestingModule({
    providers: consoleProviders([
      {path: 'projects/:org/:project/live', component: PageStub},
      {path: 'projects/:org/:project', component: PageStub},
      {path: 'inbox', component: PageStub},
      {path: 'my-work', component: PageStub},
      {path: 'org/people', component: PageStub},
    ]),
  });
  const session = TestBed.inject(ConsoleSession);
  const loading = session.load();
  answer('/v1/me', me(role));
  await loading;
  const fixture = TestBed.createComponent(Shell);
  await TestBed.inject(Router).navigateByUrl(url);
  if (!projectsFirst) return fixture;
  answer('/v1/meta', meta);
  answer('/v1/projects', {items: [project('acme/payments', 'Payments'), project('acme/ledger', 'Ledger', {your_role: 'contributor'})], next_cursor: null});
  answer('/v1/inbox', {
    items: [
      {id: 'inb_1', kind: 'handoff', ref: 'hof_1', summary: 'Handoff', created_at: '2026-12-21T09:00:00Z', actions: []},
      {id: 'inb_2', kind: 'mention', ref: 'cmt_1', summary: 'Mention', created_at: '2026-12-21T09:00:00Z', actions: []},
    ],
    next_cursor: null,
  });
  await fixture.whenStable();
  await new Promise((resolve) => setTimeout(resolve));
  await fixture.whenStable();
  return fixture;
}

describe('Shell', () => {
  afterEach(async () => {
    await page.viewport(1440, 900);
    delete document.documentElement.dataset['theme'];
    localStorage.clear();
  });

  it('shows the header with no project switcher, and the sidebar in three zones told apart by structure', async () => {
    const fixture = await renderShell();
    const element: HTMLElement = fixture.nativeElement;
    expect(element.querySelector('a.lockup')?.getAttribute('aria-label')).toBe('firefly baton, go to your inbox');
    expect(element.querySelector('a.lockup')?.getAttribute('href')).toBe('/inbox');
    expect(element.querySelector('.top .place-switch, .top .switcher')).toBeNull();
    const side = element.querySelector('.app > nav.side')!;
    expect([...side.querySelectorAll(':scope > section')].map((zone) => zone.getAttribute('aria-label'))).toEqual(['You', 'Project Payments']);
    const place = side.querySelector('section.place')!;
    expect(place.firstElementChild?.tagName.toLowerCase()).toBe('bt-place-switcher');
    expect(visibleText(place.querySelector('.place-switch .name'))).toBe('Payments');
    const labels = (zone: Element) => [...zone.querySelectorAll('.nav-list a .nav-label')].map((label) => visibleText(label));
    expect(labels(side.querySelector('section.me')!)).toEqual(['Inbox', 'My work', 'My agents']);
    expect(labels(place)).toEqual(['Overview', 'Work', 'Live', 'History', 'Settings']);
    expect(visibleText(side.querySelector('a[aria-current="page"] .nav-label'))).toBe('Live');
    expect(visibleText(side.querySelector('.side-foot a'))).toBe('Acme Organization');
    expect(element.querySelector('a[href="/inbox"].iconbtn')?.getAttribute('aria-label')).toBe('Inbox, 1 waiting');
    expect(element.querySelector('.skip')?.getAttribute('href')).toBe('#main');
  });

  it('paints the place block from the address before the projects load, and inserts nothing after', async () => {
    const fixture = await renderShell('admin', LIVE, false);
    await fixture.whenStable();
    const place = (fixture.nativeElement as HTMLElement).querySelector('.app > nav.side section.place')!;
    const before = [...place.querySelectorAll('.nav-list a')].map((link) => link.getAttribute('href'));
    expect(before).toEqual(['/projects/acme/payments', '/projects/acme/payments/work', LIVE, '/projects/acme/payments/history', '/projects/acme/payments/settings']);
    answer('/v1/meta', meta);
    answer('/v1/projects', {items: [project('acme/payments', 'Payments')], next_cursor: null});
    answer('/v1/inbox', {items: [], next_cursor: null});
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    expect([...place.querySelectorAll('.nav-list a')].map((link) => link.getAttribute('href'))).toEqual(before);
    expect(visibleText(place.querySelector('.place-switch .name'))).toBe('Payments');
  });

  it('names the place by no word of its address while the projects load: a bar for the name, a blank tile, then the name', async () => {
    const fixture = await renderShell('admin', '/projects/acme/eu-fee-launch/live', false);
    await fixture.whenStable();
    const side = (fixture.nativeElement as HTMLElement).querySelector('.app > nav.side')!;
    const place = side.querySelector('section.place')!;
    expect(side.textContent).not.toContain('eu-fee-launch');
    expect(place.getAttribute('aria-label')).toBe('Project, loading');
    expect(place.querySelector('.place-switch')?.getAttribute('aria-label')).toBe('Where you work, loading, change project');
    expect(place.querySelector('.place-tile')?.hasAttribute('data-initials')).toBe(false);
    expect((place.querySelector('.place-switch .name') as HTMLElement).getBoundingClientRect().width).toBe(112);
    // The project's five links are there from the first paint: only its name waits.
    expect(place.querySelectorAll('.nav-list a').length).toBe(5);
    answer('/v1/meta', meta);
    answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch')], next_cursor: null});
    answer('/v1/inbox', {items: [], next_cursor: null});
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    expect(visibleText(place.querySelector('.place-switch .name'))).toBe('EU fee launch');
    expect(place.querySelector('.place-tile')?.getAttribute('data-initials')).toBe('EU');
    expect(place.getAttribute('aria-label')).toBe('Project EU fee launch');
  });

  it('on the Inbox with nothing remembered, draws the place block as a skeleton until the projects load, then keeps the place', async () => {
    localStorage.clear();
    const fixture = await renderShell('member', '/inbox', false);
    await fixture.whenStable();
    const side = (fixture.nativeElement as HTMLElement).querySelector('.app > nav.side')!;
    // No guess painted first: not All projects with its two links, then a project with five.
    const place = side.querySelector('section.place')!;
    expect(place.getAttribute('aria-busy')).toBe('true');
    expect(place.querySelectorAll('.nav-list a').length).toBe(0);
    answer('/v1/meta', meta);
    answer('/v1/projects', {items: [project('acme/payments', 'Payments')], next_cursor: null});
    answer('/v1/inbox', {items: [], next_cursor: null});
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    expect(side.querySelector('section.place')?.getAttribute('aria-busy')).toBeNull();
    expect(side.querySelector('section.place')?.getAttribute('aria-label')).toBe('Project Payments');
    // The resolved place is remembered, so the next visit paints it at once.
    expect(localStorage.getItem('baton.place')).toBe('acme/payments');
  });

  it('lists each project in the place menu with its team, named as the place line names it, and its state', async () => {
    const fixture = await renderShell();
    const place = (fixture.nativeElement as HTMLElement).querySelector('.app > nav.side section.place')!;
    expect(visibleText(place.querySelector('.place-switch .sub'))).toBe('Payments team');
    await userEvent.click(place.querySelector<HTMLButtonElement>('.place-switch')!);
    await fixture.whenStable();
    const rows = [...place.querySelectorAll('.place-pop button.pick:has(.sub)')].map((row) => [visibleText(row.querySelector('b')), visibleText(row.querySelector('.sub'))]);
    expect(rows).toEqual([
      ['Payments', 'Payments team, active'],
      ['Ledger', 'Payments team, active'],
    ]);
  });

  it('swaps the place block to the organization, whose foot leads back to the last project', async () => {
    const fixture = await renderShell();
    await TestBed.inject(Router).navigateByUrl('/org/people');
    await fixture.whenStable();
    const side = (fixture.nativeElement as HTMLElement).querySelector('.app > nav.side')!;
    expect(side.querySelector('section.place')?.getAttribute('aria-label')).toBe('Acme organization');
    expect(visibleText(side.querySelector('.side-foot a'))).toBe('Back to Payments');
    expect(side.querySelector('.side-foot a')?.getAttribute('href')).toBe('/projects/acme/payments');
  });

  it('counts the organization’s people as People does, import placeholders and removed members left out', async () => {
    const fixture = await renderShell();
    await TestBed.inject(Router).navigateByUrl('/org/people');
    await fixture.whenStable();
    const person = (id: string, status: 'active' | 'deactivated', kind: 'person' | 'placeholder' = 'person') => ({id, kind, status, org_role: 'member', display_name: id, version: 1});
    await new Promise((resolve) => setTimeout(resolve));
    expect(answer('/v1/members', {items: [person('mbr_lea', 'active'), person('mbr_ana', 'active'), person('mbr_old', 'deactivated'), person('mbr_ph', 'active', 'placeholder')], next_cursor: null})).toBe(1);
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    const button = (fixture.nativeElement as HTMLElement).querySelector('.place-switch')!;
    expect(visibleText(button.querySelector('.sub'))).toBe('2 people');
    // The name starts with the words the button shows (WCAG 2.5.3), then says what the place is and what it does.
    expect(button.getAttribute('aria-label')).toBe('Acme 2 people, organization, change where you work');
    expect(button.getAttribute('aria-label')!.startsWith(visibleText(button))).toBe(true);
  });

  it('opens the search on the header button', async () => {
    const fixture = await renderShell('member');
    const element: HTMLElement = fixture.nativeElement;
    // The palette loads once the page is idle.
    await new Promise((resolve) => setTimeout(resolve, 200));
    await fixture.whenStable();
    element.querySelector<HTMLButtonElement>('.top .find')!.click();
    await fixture.whenStable();
    const palette = element.querySelector<HTMLDialogElement>('dialog.palette')!;
    expect(palette.open).toBe(true);
    expect(document.activeElement?.getAttribute('role')).toBe('combobox');
    palette.close();
  });

  it('measures the session’s ends on the server clock when the browser clock runs hours ahead', async () => {
    vi.useFakeTimers({toFake: ['Date'], now: new Date('2026-12-21T18:30:00Z')});
    try {
      const fixture = await renderShell();
      await new Promise((resolve) => setTimeout(resolve, 1_100));
      await fixture.whenStable();
      expect(TestBed.inject(Router).url).toBe(LIVE);
      expect(TestBed.inject(ConsoleSession).me()?.member.display_name).toBe('Lea Park');
      expect(fixture.nativeElement.querySelector('bt-session-expiry dialog[open]')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('passes the automated accessibility checks in light and dark', async () => {
    const fixture = await renderShell();
    await expectNoAxeViolations(fixture.nativeElement);
    TestBed.inject(Preferences).theme.set('dark');
    await fixture.whenStable();
    expect(document.documentElement.dataset['theme']).toBe('dark');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('reads the live status and shows the offline banner', async () => {
    const fixture = await renderShell();
    FakeEventSource.last!.open();
    await fixture.whenStable();
    // The connection status says whether the screen is current, never Live, which is the module's name (D264).
    expect(visibleText(fixture.nativeElement.querySelector('.top .live'))).toBe('Up to date');
    window.dispatchEvent(new Event('offline'));
    await fixture.whenStable();
    expect(visibleText(fixture.nativeElement.querySelector('.top .live'))).toBe('Offline');
    expect(fixture.nativeElement.querySelector('.top .live')?.getAttribute('data-live')).toBe('offline');
    expect(visibleText(fixture.nativeElement.querySelector('main > bt-banner'))).toContain('You are offline.');
    window.dispatchEvent(new Event('online'));
  });

  // AC-353: the header says Up to date, then Reconnecting… once the live connection drops (with In use's words test)
  it('says Reconnecting… in the header once the live connection drops while the browser stays online, and Up to date when it is back', async () => {
    const fixture = await renderShell('admin', LIVE);
    const status = () => visibleText(fixture.nativeElement.querySelector('.top .live'));
    FakeEventSource.last!.open();
    await fixture.whenStable();
    expect(status()).toBe('Up to date');
    FakeEventSource.last!.fail();
    await fixture.whenStable();
    expect(status()).toBe('Reconnecting…');
    expect(fixture.nativeElement.querySelector('.top .live')?.getAttribute('data-live')).toBe('reconnecting');
    FakeEventSource.last!.open();
    await fixture.whenStable();
    expect(status()).toBe('Up to date');
  });

  it('moves with g and a letter, opens the palette with /, and ignores keys typed in a field or when switched off', async () => {
    const fixture = await renderShell();
    const router = TestBed.inject(Router);
    (document.activeElement as HTMLElement | null)?.blur();
    await new Promise((resolve) => setTimeout(resolve, 200));
    await fixture.whenStable();
    await userEvent.keyboard('/');
    expect(document.activeElement?.getAttribute('role')).toBe('combobox');
    fixture.nativeElement.querySelector('dialog.palette').close();
    (document.activeElement as HTMLElement).blur();
    await userEvent.keyboard('gi');
    await fixture.whenStable();
    expect(router.url).toBe('/inbox');
    await userEvent.keyboard('gm');
    await fixture.whenStable();
    expect(router.url).toBe('/my-work');
    // g l opens Live of the place's project; the board's old keys are gone.
    await userEvent.keyboard('gl');
    await fixture.whenStable();
    expect(router.url).toBe(LIVE);
    await userEvent.keyboard('gb');
    expect(router.url).toBe(LIVE);
    (fixture.nativeElement.querySelector('input[aria-label="A field"]') as HTMLInputElement)?.focus();
    await userEvent.keyboard('gi');
    expect(router.url).toBe(LIVE);
    (document.activeElement as HTMLElement).blur();
    TestBed.inject(Preferences).shortcuts.set(false);
    await userEvent.keyboard('gi');
    expect(router.url).toBe(LIVE);
  });

  it('opens the menu as a sheet from the left on a phone, with the same navigation', async () => {
    await page.viewport(390, 844);
    const fixture = await renderShell();
    const element: HTMLElement = fixture.nativeElement;
    expect(getComputedStyle(element.querySelector('.app > nav.side')!).display).toBe('none');
    const menu = element.querySelector<HTMLButtonElement>('.menu-btn')!;
    menu.click();
    await fixture.whenStable();
    const drawer = element.querySelector<HTMLDialogElement>('#bt-drawer')!;
    expect(drawer.matches(':modal')).toBe(true);
    expect(menu.getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Close the menu');
    const names = (root: Element) => [...root.querySelectorAll('a .nav-label')].map((label) => visibleText(label));
    expect(names(drawer)).toEqual(names(element.querySelector('.app > nav.side')!));
    expect(names(drawer)).toContain('My agents');
    await expectNoAxeViolations(drawer);
  });

  it('opens the place menu with p on a phone too: the menu sheet first, then its switcher', async () => {
    await page.viewport(390, 844);
    const fixture = await renderShell();
    const element: HTMLElement = fixture.nativeElement;
    (document.activeElement as HTMLElement | null)?.blur();
    await userEvent.keyboard('p');
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    const drawer = element.querySelector<HTMLDialogElement>('#bt-drawer')!;
    expect(drawer.matches(':modal')).toBe(true);
    await expect.poll(() => drawer.querySelector('.place-switch')?.getAttribute('aria-expanded')).toBe('true');
  });

  it('says on every page that a break-glass session is short and narrow, and when it ends (R61.8)', async () => {
    TestBed.configureTestingModule({providers: consoleProviders([{path: 'org/people', component: PageStub}])});
    const session = TestBed.inject(ConsoleSession);
    const loading = session.load();
    const reader = me('admin');
    reader.principal.break_glass = true;
    reader.principal.session_expires_at = '2026-12-21T10:40:00Z';
    answer('/v1/me', reader);
    await loading;
    const fixture = TestBed.createComponent(Shell);
    await TestBed.inject(Router).navigateByUrl('/org/people');
    await fixture.whenStable();
    expect(visibleText((fixture.nativeElement as HTMLElement).querySelector('main bt-banner'))).toBe(
      'You signed in as a break-glass admin This session ends at 11:40 and reaches only sign-in, people and what you can read. Every Acme admin was told.',
    );
  });

  it('collapses the sidebar to a rail of named icons and remembers it', async () => {
    const fixture = await renderShell();
    const element: HTMLElement = fixture.nativeElement;
    const side = element.querySelector<HTMLElement>('.app > nav.side')!;
    side.querySelector<HTMLButtonElement>('.side-foot button')!.click();
    await fixture.whenStable();
    expect(side.hasAttribute('data-rail')).toBe(true);
    expect(side.getBoundingClientRect().width).toBe(64);
    expect(side.querySelector('a')?.getAttribute('data-tip')).toBe('Inbox');
    expect(localStorage.getItem('baton.nav.rail')).toBe('rail');
    // The rail hides the place's name visually only: the switcher still says which place it changes (WCAG 4.1.2).
    // Its name reads as one phrase, with no space before the comma.
    const switcher = page.elementLocator(side).getByRole('button', {name: /^Payments\b.*\S, change project$/});
    await expect.element(switcher).toBeInTheDocument();
  });

  it('says Paused at a past moment with no tip, since the as-of banner under the header says the moment in words', async () => {
    const fixture = await renderShell();
    await TestBed.inject(Router).navigateByUrl(`${LIVE}?as_of=2026-12-20T16:00:00Z`);
    await fixture.whenStable();
    const paused = fixture.nativeElement.querySelector('bt-live-status [data-live="paused"]') as HTMLElement;
    expect(visibleText(paused)).toBe('Paused');
    expect(paused.hasAttribute('data-tip')).toBe(false);
    expect(visibleText(fixture.nativeElement.querySelector('section.asof'))).toContain('As of Dec 20, 17:00.');
  });

  it('shows the past moment as a banner across the shell, and Back to now drops it', async () => {
    const fixture = await renderShell();
    await TestBed.inject(Router).navigateByUrl(`${LIVE}?as_of=2026-12-20T16:00:00Z`);
    await fixture.whenStable();
    const banner = fixture.nativeElement.querySelector('section.asof') as HTMLElement;
    expect(visibleText(banner)).toContain('As of Dec 20, 17:00. This is Payments as it was then; nothing here can be changed.');
    expect(document.documentElement.hasAttribute('data-as-of')).toBe(true);
    // The lockup opens the Inbox at now; Live and History keep the moment.
    expect(fixture.nativeElement.querySelector('a.lockup')?.getAttribute('href')).toBe('/inbox');
    [...banner.querySelectorAll<HTMLButtonElement>('button')].find((button) => button.textContent?.includes('Back to now'))!.click();
    await new Promise((resolve) => setTimeout(resolve, 50));
    await fixture.whenStable();
    expect(TestBed.inject(Router).url).toBe(LIVE);
    expect(fixture.nativeElement.querySelector('section.asof')).toBeNull();
  });
});
