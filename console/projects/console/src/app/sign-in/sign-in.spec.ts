import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, leftTo, meta} from '../../testing/console-testing';
import {SignIn} from './sign-in';

async function render(url: string, metaAnswer: unknown = meta, status = 200) {
  TestBed.configureTestingModule({providers: consoleProviders([{path: 'sign-in', component: SignIn}])});
  await TestBed.inject(Router).navigateByUrl(url);
  const fixture = TestBed.createComponent(SignIn);
  answer('/v1/meta', metaAnswer, status);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  return Object.assign(element, {stable: () => fixture.whenStable()});
}

describe('SignIn', () => {
  it('names the organization and the identity provider on the one amber button', async () => {
    const element = await render('/sign-in');
    expect(visibleText(element.querySelector('h1'))).toBe('Sign in to Acme');
    expect(getComputedStyle(element.querySelector('h1')!).fontSize).toBe('28px');
    expect(element.querySelector('.gate-card')!.getBoundingClientRect().width).toBeLessThanOrEqual(440);
    const button = element.querySelector<HTMLButtonElement>('button.primary')!;
    expect(visibleText(button)).toBe('Sign in with Acme ID');
    expect(visibleText(element.querySelector('.fine'))).toBe(
      'baton shows who and which agents work on which part of the work. It keeps what sessions report: the parts they claim, times and outcomes; never the contents of your documents or what you type.',
    );
    await expectNoAxeViolations(element);
  });

  it('signs in through the BFF and comes back to the page the reader was on', async () => {
    const element = await render('/sign-in?return_to=%2Fprojects%2Facme%2Fpayments%2Flive%2Fin-use');
    element.querySelector<HTMLButtonElement>('button.primary')!.click();
    expect(leftTo.at(-1)).toBe('/auth/login?return_to=%2Fprojects%2Facme%2Fpayments%2Flive%2Fin-use');
    await element.stable();
    expect(visibleText(element.querySelector('button.primary'))).toBe('Signing you in…');
  });

  it('says why the reader was signed out and where sign-in leads back to', async () => {
    const element = await render('/sign-in?ended=absolute&return_to=%2Fprojects%2Facme%2Fpayments%2Flive');
    expect(visibleText(element.querySelector('bt-banner'))).toBe('You were signed out after 12 hours Sign in again to go back to Live.');
  });

  it('shows the identity provider’s refusal and an inactive membership', async () => {
    expect(visibleText((await render('/sign-in?problem=access-denied')).querySelector('bt-banner'))).toBe(
      'Acme ID did not sign you in It answered “access denied”. Try again, or ask your admin if it keeps happening.',
    );
    TestBed.resetTestingModule();
    expect(visibleText((await render('/sign-in?problem=membership-inactive')).querySelector('bt-banner'))).toBe(
      'Your membership of Acme is not active Ask an Acme admin to reactivate it.',
    );
  });

  // AC-428 (in part: the invitation's withdrawal and its journal entry are the server's tests): the refused sign-in's words
  it('asks a reader no invitation lets in for one, naming the organization as getMeta does when the address names it, else by the slug', async () => {
    const notice = async (url: string) => visibleText((await render(url)).querySelector('bt-banner'));
    expect(await notice('/sign-in?problem=invitation-required&org=acme')).toBe('You are not a member of Acme Ask an Acme admin for an invitation.');
    TestBed.resetTestingModule();
    // A slug getMeta does not name reads as sent, so the page never tells whether an organization has it.
    expect(await notice('/sign-in?problem=invitation-required&org=globex')).toBe('You are not a member of globex Ask an admin of globex for an invitation.');
    TestBed.resetTestingModule();
    expect(await notice('/sign-in?problem=invitation-required')).toBe('You are not a member of an organization here Ask an admin of your organization for an invitation.');
  });

  it('says baton is not answering and keeps the button off', async () => {
    const element = await render('/sign-in', {type: 'x/unavailable', title: 'unavailable', status: 503}, 503);
    expect(visibleText(element.querySelector('bt-banner'))).toBe('baton is not answering Your agents keep working. Try again in a moment.');
    expect(element.querySelector<HTMLButtonElement>('button.primary')!.disabled).toBe(true);
  });
});


describe('SignIn with organization sign-in (R61.6, ADR 0049 decision 4)', () => {
  const withProviders = {...meta, auth: {...meta.auth, organization_providers: true}};

  it('asks for the work email first when an organization of this deployment signs in through its own provider', async () => {
    const element = await render('/sign-in?return_to=%2Finbox', withProviders);
    const field = element.querySelector<HTMLInputElement>('input[type="email"]')!;
    expect(element.querySelector(`label[for="${field.id}"]`)?.textContent?.trim()).toBe('Work email');
    expect(field.autocomplete).toBe('email');
    field.value = 'omar@acme.example';
    field.dispatchEvent(new Event('input'));
    element.querySelector<HTMLButtonElement>('button.primary')!.click();
    expect(leftTo.at(-1)).toBe('/auth/login?login_hint=omar%40acme.example&return_to=%2Finbox');
    await expectNoAxeViolations(element);
  });

  it('keeps the deployment’s provider one press away, for break-glass admins', async () => {
    const element = await render('/sign-in', withProviders);
    const other = [...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Sign in with Acme ID instead')!;
    other.click();
    expect(leftTo.at(-1)).toBe('/auth/login?provider=deployment&return_to=%2Finbox');
  });

  it('names the organization’s provider on the button for ?org=, and asks baton only about that organization', async () => {
    TestBed.configureTestingModule({providers: consoleProviders([{path: 'sign-in', component: SignIn}])});
    await TestBed.inject(Router).navigateByUrl('/sign-in?org=acme');
    const fixture = TestBed.createComponent(SignIn);
    const request = http().expectOne((one) => one.url === '/v1/meta');
    expect(request.request.params.get('organization')).toBe('acme');
    request.flush({...withProviders, auth: {...withProviders.auth, organization_provider: {id: 'idp_1', kind: 'entra_id', name: 'Acme Entra ID'}}});
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('input[type="email"]')).toBeNull();
    const button = element.querySelector<HTMLButtonElement>('button.primary')!;
    expect(visibleText(button)).toBe('Sign in with Acme Entra ID');
    button.click();
    expect(leftTo.at(-1)).toBe('/auth/login?organization=acme&return_to=%2Finbox');
  });

  it('keeps the organization of ?org= on the deployment’s provider, so a break-glass admin reaches the second-factor check', async () => {
    const element = await render('/sign-in?org=acme', {...withProviders, auth: {...withProviders.auth, organization_provider: {id: 'idp_1', kind: 'entra_id', name: 'Acme Entra ID'}}});
    expect(visibleText(element.querySelector('button.primary'))).toBe('Sign in with Acme Entra ID');
    const other = [...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Sign in with Acme ID instead');
    expect(other?.classList.contains('primary')).toBe(false);
    other!.click();
    expect(leftTo.at(-1)).toBe('/auth/login?provider=deployment&organization=acme&return_to=%2Finbox');
    await expectNoAxeViolations(element);
  });

  it('keeps ?org= on the deployment’s provider when that organization’s own provider is off and the page asks for the email', async () => {
    const element = await render('/sign-in?org=acme', withProviders);
    const other = [...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Sign in with Acme ID instead')!;
    other.click();
    expect(leftTo.at(-1)).toBe('/auth/login?provider=deployment&organization=acme&return_to=%2Finbox');
  });

  it('says the organization requires its provider, and that stopped agents work again after signing in there', async () => {
    const element = await render('/sign-in?problem=provider-required&org=acme', {...withProviders, auth: {...withProviders.auth, organization_provider: {id: 'idp_1', kind: 'entra_id', name: 'Acme Entra ID'}}});
    expect(visibleText(element.querySelector('bt-banner'))).toBe('Acme signs in through Acme Entra ID Sign in with Acme Entra ID to go on. If your agents or devices stopped, they work again once you do.');
    expect(visibleText(element.querySelector('button.primary'))).toBe('Sign in with Acme Entra ID');
  });

  it('says a break-glass sign-in needs its second factor, an email that needs a link, and an account linked to someone else', async () => {
    expect(visibleText((await render('/sign-in?problem=second-factor-required')).querySelector('bt-banner'))).toBe(
      'Break-glass sign-in needs a second factor Acme ID signed you in without one. Sign in again and finish its second step, such as a one-time code.',
    );
    TestBed.resetTestingModule();
    expect(visibleText((await render('/sign-in?problem=link-required')).querySelector('bt-banner'))).toBe(
      'Ask an Acme admin for a link Your email belongs to a member of Acme who signs in another way. A link from an admin moves that sign-in to you, with its work.',
    );
    TestBed.resetTestingModule();
    expect(visibleText((await render('/sign-in?problem=transition-not-allowed')).querySelector('bt-banner'))).toBe(
      'That account belongs to someone else in Acme It is linked to another member, so nothing changed. Sign in with your own account, or ask an Acme admin.',
    );
  });
});
