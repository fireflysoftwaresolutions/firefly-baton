import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {page, userEvent} from 'vitest/browser';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../core/session';
import {Preferences} from '../core/preferences';
import {FakeEventSource, answer, consoleProviders, me, meta, project} from '../../testing/console-testing';
import {Shell} from './shell';

@Component({template: `<h1>Board</h1><input aria-label="A field" />`})
class BoardStub {}

async function renderShell() {
  TestBed.configureTestingModule({
    providers: consoleProviders([
      {path: 'board', component: BoardStub},
      {path: 'inbox', component: BoardStub},
    ]),
  });
  const session = TestBed.inject(ConsoleSession);
  const loading = session.load();
  answer('/v1/me', me());
  await loading;
  const fixture = TestBed.createComponent(Shell);
  await TestBed.inject(Router).navigateByUrl('/board');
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

  it('shows the header, the three groups of the sidebar and the current page', async () => {
    const fixture = await renderShell();
    const element: HTMLElement = fixture.nativeElement;
    expect(element.querySelector('a.lockup')?.getAttribute('aria-label')).toBe('firefly baton, go to the board');
    expect(visibleText(element.querySelector('bt-project-switcher .key'))).toBe('acme/payments');
    expect([...element.querySelectorAll('.side .group')].map((group) => group.textContent?.trim())).toEqual(['Now', 'Payments', 'Acme']);
    const current = element.querySelector('.side a[aria-current="page"]');
    expect(visibleText(current?.querySelector('.label') ?? null)).toBe('Board');
    expect(element.querySelector('a[href="/inbox"].iconbtn')?.getAttribute('aria-label')).toBe('Inbox, 1 waiting');
    expect(element.querySelector('.skip')?.getAttribute('href')).toBe('#main');
  });

  it('measures the session’s ends on the server clock when the browser clock runs hours ahead', async () => {
    vi.useFakeTimers({toFake: ['Date'], now: new Date('2026-12-21T18:30:00Z')});
    try {
      const fixture = await renderShell();
      await new Promise((resolve) => setTimeout(resolve, 1_100));
      await fixture.whenStable();
      expect(TestBed.inject(Router).url).toBe('/board');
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
    expect(visibleText(fixture.nativeElement.querySelector('.header-live'))).toBe('Live');
    window.dispatchEvent(new Event('offline'));
    await fixture.whenStable();
    expect(visibleText(fixture.nativeElement.querySelector('.header-live'))).toBe('Offline');
    expect(visibleText(fixture.nativeElement.querySelector('.shell-banner'))).toContain('You are offline.');
    window.dispatchEvent(new Event('online'));
  });

  it('moves with g and a letter, focuses search with /, and ignores keys typed in a field or when switched off', async () => {
    const fixture = await renderShell();
    const router = TestBed.inject(Router);
    (document.activeElement as HTMLElement | null)?.blur();
    await userEvent.keyboard('/');
    expect(document.activeElement?.getAttribute('type')).toBe('search');
    (document.activeElement as HTMLElement).blur();
    await userEvent.keyboard('gi');
    await fixture.whenStable();
    expect(router.url).toBe('/inbox');
    (fixture.nativeElement.querySelector('input[aria-label="A field"]') as HTMLInputElement)?.focus();
    await userEvent.keyboard('gb');
    expect(router.url).toBe('/inbox');
    (document.activeElement as HTMLElement).blur();
    TestBed.inject(Preferences).shortcuts.set(false);
    await userEvent.keyboard('gb');
    expect(router.url).toBe('/inbox');
  });

  it('opens the menu as a sheet from the left on a phone, with the same navigation', async () => {
    await page.viewport(390, 844);
    const fixture = await renderShell();
    const element: HTMLElement = fixture.nativeElement;
    expect(getComputedStyle(element.querySelector('.side')!).display).toBe('none');
    const menu = element.querySelector<HTMLButtonElement>('.menu-btn')!;
    menu.click();
    await fixture.whenStable();
    const drawer = element.querySelector<HTMLDialogElement>('#bt-drawer')!;
    expect(drawer.matches(':modal')).toBe(true);
    expect(menu.getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Close the menu');
    const names = (root: Element) => [...root.querySelectorAll('nav a .label')].map((label) => label.textContent?.trim());
    expect(names(drawer)).toEqual(names(element.querySelector('.side')!));
    expect(names(drawer)).toContain('Lessons');
    await expectNoAxeViolations(drawer);
  });
});
