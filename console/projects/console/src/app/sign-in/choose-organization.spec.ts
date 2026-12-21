import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me} from '../../testing/console-testing';
import {ChooseOrganization} from './choose-organization';

@Component({template: '<h1>Board</h1>'})
class Board {}

const ORGANIZATIONS = {items: [{slug: 'acme', name: 'Acme'}, {slug: 'firefly-studio', name: 'Firefly Studio'}, {slug: 'northwind', name: 'Northwind'}]};

async function render(list: unknown = ORGANIZATIONS, status = 200) {
  TestBed.configureTestingModule({providers: consoleProviders([{path: 'choose-organization', component: ChooseOrganization}, {path: 'board', component: Board}])});
  await TestBed.inject(Router).navigateByUrl('/choose-organization?return_to=%2Fboard');
  const fixture = TestBed.createComponent(ChooseOrganization);
  answer('/auth/organizations', list, status);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  };
  return {fixture, element, settle};
}

const row = (element: HTMLElement, name: string) => [...element.querySelectorAll<HTMLButtonElement>('button.row-link')].find((one) => one.textContent?.trim() === name)!;

describe('ChooseOrganization', () => {
  it('lists the person’s organizations as one gate of rows, each row one target', async () => {
    const {fixture, element} = await render();
    expect(visibleText(element.querySelector('h1'))).toBe('Choose an organization');
    expect(visibleText(element.querySelector('.lead'))).toBe('You belong to 3 organizations here.');
    expect([...element.querySelectorAll('.row-item')].map((item) => visibleText(item))).toEqual(['AC Acme acme', 'FS Firefly Studio firefly-studio', 'NO Northwind northwind']);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('opens the chosen organization and goes where the reader was going', async () => {
    const {element, settle} = await render();
    row(element, 'Acme').click();
    await settle();
    expect(visibleText(element.querySelector('[aria-busy=true]'))).toBe('Opening Acme…');
    const choose = http().expectOne('/auth/organizations/acme:choose');
    expect(choose.request.method).toBe('POST');
    choose.flush({organization: {slug: 'acme', name: 'Acme'}, return_to: '/board'});
    await settle();
    answer('/v1/me', me());
    await settle();
    expect(TestBed.inject(Router).url).toBe('/board');
  });

  it('says a membership is not active and keeps the list to choose another', async () => {
    const {element, settle} = await render();
    row(element, 'Northwind').click();
    await settle();
    http()
      .expectOne('/auth/organizations/northwind:choose')
      .flush({type: 'https://baton.firefly.dev/problems/membership-inactive', title: 'membership inactive', status: 403, slug: 'membership-inactive'}, {status: 403, statusText: 'Forbidden'});
    await settle();
    expect(visibleText(element.querySelector('bt-banner'))).toBe('Your membership of Northwind is not active Ask a Northwind admin to reactivate it, or choose another organization.');
    expect(row(element, 'Acme').disabled).toBe(false);
  });

  it('asks to sign in again once the pending sign-in ran out', async () => {
    const {element} = await render({type: 'x/unauthorized', title: 'unauthorized', status: 401}, 401);
    expect(visibleText(element.querySelector('.lead'))).toBe('Your sign-in waited more than 5 minutes for a choice.');
    expect(element.querySelector('a.btn.primary')?.getAttribute('href')).toBe('/auth/login?return_to=%2Fboard');
  });
});
