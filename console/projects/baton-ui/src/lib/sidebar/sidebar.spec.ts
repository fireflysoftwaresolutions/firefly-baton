import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router, provideRouter} from '@angular/router';
import {expectNoAxeViolations, visibleText} from '../../../testing';
import {Tips} from '../tooltip/tooltip';
import {type NavGroup, Sidebar} from './sidebar';

@Component({template: ''})
class Blank {}

const GROUPS: NavGroup[] = [
  {
    id: 'now',
    heading: 'Now',
    items: [
      {label: 'Board', icon: 'radio', link: '/board'},
      {label: 'Inbox', icon: 'inbox', link: '/inbox', count: 5, countWords: '5 waiting'},
    ],
  },
  {
    id: 'project',
    heading: 'EU fee launch',
    collapsible: true,
    items: [
      {label: 'Overview', icon: 'folder-kanban', link: ['/p', 'acme', 'eu-fee-launch'], exact: true},
      {label: 'Claims map', icon: 'folder-tree', link: ['/p', 'acme', 'eu-fee-launch', 'claims']},
    ],
  },
  {id: 'org', heading: 'Acme', collapsible: true, openByDefault: false, items: [{label: 'Members', icon: 'users', link: '/members'}]},
];

@Component({
  imports: [Sidebar],
  template: `<div style="height: 600px; display: grid; grid-template-columns: var(--side) minmax(0, 1fr)"><nav bt-sidebar aria-label="Main" [groups]="groups" [(rail)]="rail"></nav></div>`,
})
class Host {
  readonly groups = GROUPS;
  readonly rail = signal(false);
}

async function render(url = '/board') {
  localStorage.removeItem('baton.nav.project');
  localStorage.removeItem('baton.nav.org');
  TestBed.configureTestingModule({providers: [provideRouter([{path: '**', component: Blank}])]});
  await TestBed.inject(Router).navigateByUrl(url);
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const nav = fixture.nativeElement.querySelector('nav') as HTMLElement;
  const list = (id: string) => nav.querySelector(`#nav-l-${id}`) as HTMLElement;
  return {fixture, nav, list};
}

describe('Sidebar', () => {
  it('marks the current page with the selected background and a semibold label, never amber', async () => {
    const {fixture, nav} = await render('/board');
    const current = nav.querySelector('a[aria-current=page]') as HTMLElement;
    expect(visibleText(current)).toBe('Board');
    expect(getComputedStyle(current).backgroundColor).toBe('rgb(227, 223, 212)');
    expect(getComputedStyle(current).fontWeight).toBe('600');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('opens and closes a group with its heading button, and remembers it per browser', async () => {
    const {fixture, nav, list} = await render('/board');
    const head = nav.querySelector('#nav-h-project') as HTMLButtonElement;
    expect(head.getAttribute('aria-expanded')).toBe('true');
    head.click();
    await fixture.whenStable();
    expect(head.getAttribute('aria-expanded')).toBe('false');
    expect(list('project').hidden).toBe(true);
    expect(localStorage.getItem('baton.nav.project')).toBe('closed');
  });

  it('starts the organization group closed for members, but opens the group of the current page', async () => {
    const first = await render('/board');
    expect(first.list('org').hidden).toBe(true);
    first.fixture.destroy();
    TestBed.resetTestingModule();
    const {list} = await render('/members');
    expect(list('org').hidden).toBe(false);
  });

  it('says the count after the label for screen readers', async () => {
    const {nav} = await render('/board');
    const inbox = [...nav.querySelectorAll('a')].find((link) => link.textContent?.includes('Inbox'))!;
    expect(inbox.querySelector('.vh')?.textContent).toBe(', 5 waiting');
    expect(inbox.querySelector('.count')?.getAttribute('aria-hidden')).toBe('true');
  });

  it('collapses to a 64 px rail of named icons with tooltips, and expands again', async () => {
    const {fixture, nav, list} = await render('/board');
    const toggle = nav.querySelector('.side-foot button') as HTMLButtonElement;
    expect(visibleText(toggle)).toBe('Collapse sidebar');
    toggle.click();
    await fixture.whenStable();
    expect(nav.hasAttribute('data-rail')).toBe(true);
    expect(nav.getBoundingClientRect().width).toBe(64);
    expect(list('org').hidden).toBe(false);
    const board = nav.querySelector('a') as HTMLElement;
    expect(board.getAttribute('data-tip')).toBe('Board');
    expect((board.querySelector('.nav-label') as HTMLElement).getBoundingClientRect().width).toBe(1);
    TestBed.inject(Tips).watch();
    board.dispatchEvent(new PointerEvent('pointerover', {bubbles: true}));
    expect(TestBed.inject(Tips).current()).toBe('Board');
    TestBed.inject(Tips).hide();
    expect(toggle.textContent?.trim()).toBe('Expand sidebar');
    await expectNoAxeViolations(fixture.nativeElement);
  });
});
