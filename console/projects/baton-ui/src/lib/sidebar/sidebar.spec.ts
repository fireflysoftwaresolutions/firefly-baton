import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router, provideRouter} from '@angular/router';
import {expectNoAxeViolations, visibleText} from '../../../testing';
import {Tips} from '../tooltip/tooltip';
import {type NavItem, type NavPlace, Sidebar} from './sidebar';

@Component({template: ''})
class Blank {}

const MINE: NavItem[] = [
  {label: 'Inbox', icon: 'inbox', link: '/inbox', count: 7, countWords: '7 waiting'},
  {label: 'My work', icon: 'list-checks', link: '/my-work'},
  {label: 'My agents', icon: 'bot', link: '/my-agents'},
];
const PROJECT: NavPlace = {
  kind: 'project',
  label: 'Project EU fee launch',
  items: [
    {label: 'Overview', icon: 'house', link: ['/projects', 'acme', 'eu-fee-launch'], exact: true},
    {label: 'Work', icon: 'square-kanban', link: ['/projects', 'acme', 'eu-fee-launch', 'work']},
    {label: 'Live', icon: 'radio', link: ['/projects', 'acme', 'eu-fee-launch', 'live']},
    {label: 'History', icon: 'history', link: ['/projects', 'acme', 'eu-fee-launch', 'history']},
    {label: 'Settings', icon: 'settings', link: ['/projects', 'acme', 'eu-fee-launch', 'settings']},
  ],
};

@Component({
  imports: [Sidebar],
  template: `
    <div style="height: 700px; display: grid; grid-template-columns: var(--side) minmax(0, 1fr)">
      <nav bt-sidebar aria-label="Main" reader="Lea Park" [mine]="mine" [place]="place()" [foot]="foot" [(rail)]="rail">
        <button place-switch type="button" class="place-switch">EU fee launch</button>
      </nav>
    </div>
  `,
})
class Host {
  readonly mine = MINE;
  readonly place = signal<NavPlace>(PROJECT);
  readonly foot: NavItem = {label: 'Acme', sub: 'Organization', icon: 'building-2', link: '/org/people'};
  readonly rail = signal(false);
}

async function render(url = '/projects/acme/eu-fee-launch/live') {
  TestBed.configureTestingModule({providers: [provideRouter([{path: '**', component: Blank}])]});
  await TestBed.inject(Router).navigateByUrl(url);
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const nav = fixture.nativeElement.querySelector('nav') as HTMLElement;
  return {fixture, nav};
}

describe('Sidebar', () => {
  it('has three zones told apart by structure: your own area, the place block with its switcher first, and the foot', async () => {
    const {fixture, nav} = await render();
    const zones = [...nav.querySelectorAll(':scope > section')];
    expect(zones.map((zone) => zone.getAttribute('aria-label'))).toEqual(['You', 'Project EU fee launch']);
    expect(nav.querySelector('h2')).toBeNull();
    expect(visibleText(zones[0].querySelector('.me-who'))).toBe('LP Lea Park');
    expect([...zones[0].querySelectorAll('a')].map((link) => visibleText(link))).toEqual(['Inbox 7', 'My work', 'My agents']);
    // The switcher is the place block's first child, then the place's five links in their fixed order.
    expect(zones[1].firstElementChild?.classList).toContain('place-switch');
    expect([...zones[1].querySelectorAll('a')].map((link) => visibleText(link))).toEqual(['Overview', 'Work', 'Live', 'History', 'Settings']);
    expect(visibleText(nav.querySelector('.side-foot a'))).toBe('Acme Organization');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('marks the current module, and only it, with aria-current="page"', async () => {
    const {nav} = await render('/projects/acme/eu-fee-launch/live/in-use');
    const current = [...nav.querySelectorAll('[aria-current="page"]')].map((link) => visibleText(link));
    expect(current).toEqual(['Live']);
  });

  it('keeps the Overview current only on its own address', async () => {
    const {nav} = await render('/projects/acme/eu-fee-launch');
    expect([...nav.querySelectorAll('[aria-current="page"]')].map((link) => visibleText(link))).toEqual(['Overview']);
  });

  it('says the inbox count in words after its name, once', async () => {
    const {nav} = await render();
    const inbox = nav.querySelector('section[aria-label="You"] a') as HTMLAnchorElement;
    expect(inbox.querySelector('.count')?.getAttribute('aria-hidden')).toBe('true');
    expect(inbox.querySelector('.vh')?.textContent).toBe(', 7 waiting');
  });

  it('collapses to a rail that keeps every link named in its tooltip, and the foot', async () => {
    const {fixture, nav} = await render();
    TestBed.inject(Tips);
    fixture.componentInstance.rail.set(true);
    await fixture.whenStable();
    expect(nav.hasAttribute('data-rail')).toBe(true);
    const links = [...nav.querySelectorAll('a')];
    expect(links.map((link) => link.getAttribute('data-tip'))).toEqual(['Inbox', 'My work', 'My agents', 'Overview', 'Work', 'Live', 'History', 'Settings', 'Acme']);
    expect((nav.querySelector('.side-foot button') as HTMLElement).getAttribute('data-tip')).toBe('Expand sidebar');
  });

  it('shows the organization’s pages when the place is the organization', async () => {
    const {fixture, nav} = await render('/org/people');
    fixture.componentInstance.place.set({kind: 'org', label: 'Acme organization', items: [{label: 'People', icon: 'users', link: '/org/people'}]});
    await fixture.whenStable();
    expect(nav.querySelector('section.place')?.getAttribute('aria-label')).toBe('Acme organization');
    expect(nav.querySelector('section.place')?.getAttribute('data-kind')).toBe('org');
    expect([...nav.querySelectorAll('[aria-current="page"]')].map((link) => visibleText(link))).toEqual(['People']);
  });
});
