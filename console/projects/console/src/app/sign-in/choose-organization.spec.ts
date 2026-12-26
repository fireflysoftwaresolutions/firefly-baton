import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {userEvent} from 'vitest/browser';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, leftTo, me} from '../../testing/console-testing';
import {ChooseOrganization} from './choose-organization';
import {SIGN_IN_CSRF} from './sign-in-csrf';

@Component({template: '<h1>Work</h1>'})
class Work {}

const WORK = '/projects/acme/eu-fee-launch/work';

const ORGANIZATIONS = {items: [{slug: 'acme', name: 'Acme'}, {slug: 'firefly-studio', name: 'Firefly Studio'}, {slug: 'northwind', name: 'Northwind'}], email: 'lea@acme.example'};

async function render(list: unknown = ORGANIZATIONS, status = 200) {
  // The pending sign-in's CSRF cookie, as the callback set it next to __Host-baton_signin (D180).
  TestBed.configureTestingModule({providers: [...consoleProviders([{path: 'choose-organization', component: ChooseOrganization}, {path: 'projects/:org/:project/work', component: Work}]), {provide: SIGN_IN_CSRF, useValue: () => 'csrf-signin-7Hq'}]});
  await TestBed.inject(Router).navigateByUrl(`/choose-organization?return_to=${encodeURIComponent(WORK)}`);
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
  // AC-364: the chooser's sentence over the server's list (test_auth_chooser_three_organizations.py)
  it('lists the person’s organizations as one gate of rows, each row one target', async () => {
    const {fixture, element} = await render();
    expect(visibleText(element.querySelector('h1'))).toBe('Choose an organization');
    expect(visibleText(element.querySelector('.lead'))).toBe('You signed in as lea@acme.example, who belongs to 3 organizations here.');
    expect([...element.querySelectorAll('.row-item')].map((item) => visibleText(item))).toEqual(['AC Acme acme', 'FS Firefly Studio firefly-studio', 'NO Northwind northwind']);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('counts the organizations without naming an email the provider did not give', async () => {
    const {element} = await render({items: ORGANIZATIONS.items});
    expect(visibleText(element.querySelector('.lead'))).toBe('You belong to 3 organizations here.');
  });

  it('opens the chosen organization with the pending sign-in’s CSRF token and goes where the reader was going', async () => {
    const {element, settle} = await render();
    row(element, 'Acme').click();
    await settle();
    expect(visibleText(element.querySelector('[aria-busy=true]'))).toBe('Opening Acme…');
    const choose = http().expectOne('/auth/organizations/acme:choose');
    expect(choose.request.method).toBe('POST');
    expect(choose.request.headers.get('X-Baton-CSRF')).toBe('csrf-signin-7Hq');
    choose.flush({organization: {slug: 'acme', name: 'Acme'}, return_to: WORK});
    await settle();
    answer('/v1/me', me());
    await settle();
    expect(TestBed.inject(Router).url).toBe(WORK);
  });

  it('finishes a broker sign-in on the server with a full page load, and sends any other server path to the inbox', async () => {
    leftTo.length = 0;
    const {element, settle} = await render();
    row(element, 'Acme').click();
    await settle();
    http().expectOne('/auth/organizations/acme:choose').flush({organization: {slug: 'acme', name: 'Acme'}, return_to: '/auth/broker/authorize'});
    await settle();
    answer('/v1/me', me());
    await settle();
    expect(leftTo).toEqual(['/auth/broker/authorize']);
    expect(TestBed.inject(Router).url).not.toBe('/inbox');

    TestBed.resetTestingModule();
    leftTo.length = 0;
    const other = await render();
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl');
    row(other.element, 'Acme').click();
    await other.settle();
    http().expectOne('/auth/organizations/acme:choose').flush({organization: {slug: 'acme', name: 'Acme'}, return_to: '/auth/logout'});
    await other.settle();
    answer('/v1/me', me());
    await other.settle();
    expect(leftTo).toEqual([]);
    expect(navigate).toHaveBeenCalledWith('/inbox');
  });

  it('keeps keyboard focus on the chosen organization while it opens and after baton refuses it', async () => {
    const {element, settle} = await render();
    row(element, 'Northwind').focus();
    await userEvent.keyboard('{Enter}');
    await settle();
    // While it opens: the same row, saying so, focused, and looking disabled without being disabled.
    const opening = document.activeElement as HTMLButtonElement;
    expect([opening.matches('button.row-link'), visibleText(opening), opening.disabled, opening.getAttribute('aria-disabled')]).toEqual([true, 'Opening Northwind…', false, 'true']);
    http()
      .expectOne('/auth/organizations/northwind:choose')
      .flush({type: 'https://baton.firefly.dev/problems/membership-inactive', title: 'membership inactive', status: 403, slug: 'membership-inactive'}, {status: 403, statusText: 'Forbidden'});
    await settle();
    expect(document.activeElement).toBe(row(element, 'Northwind'));
    expect(row(element, 'Northwind').getAttribute('aria-disabled')).toBeNull();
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

  it('asks to sign in again when baton refuses the choice for another reason than the membership', async () => {
    const {element, settle} = await render();
    row(element, 'Acme').click();
    await settle();
    http()
      .expectOne('/auth/organizations/acme:choose')
      .flush({type: 'https://baton.firefly.dev/problems/forbidden', title: 'forbidden', status: 403, slug: 'forbidden'}, {status: 403, statusText: 'Forbidden'});
    await settle();
    expect(visibleText(element.querySelector('bt-banner'))).toBe('baton could not finish this sign-in Nothing was chosen. Sign in again to choose an organization.');
    expect(element.querySelector('a.btn.primary')?.getAttribute('href')).toBe(`/auth/login?return_to=${encodeURIComponent(WORK)}`);
  });

  it('asks to sign in again once the pending sign-in ran out', async () => {
    const {element} = await render({type: 'x/unauthorized', title: 'unauthorized', status: 401}, 401);
    expect(visibleText(element.querySelector('.lead'))).toBe('Your sign-in waited more than 5 minutes for a choice.');
    expect(element.querySelector('a.btn.primary')?.getAttribute('href')).toBe(`/auth/login?return_to=${encodeURIComponent(WORK)}`);
  });
});
