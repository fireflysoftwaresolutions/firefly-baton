import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, leftTo, meta} from '../../testing/console-testing';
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
    const element = await render('/sign-in?return_to=%2Fp%2Facme%2Fpayments%2Fclaims');
    element.querySelector<HTMLButtonElement>('button.primary')!.click();
    expect(leftTo.at(-1)).toBe('/auth/login?return_to=%2Fp%2Facme%2Fpayments%2Fclaims');
    await element.stable();
    expect(visibleText(element.querySelector('button.primary'))).toBe('Signing you in…');
  });

  it('says why the reader was signed out and where sign-in leads back to', async () => {
    const element = await render('/sign-in?ended=absolute&return_to=%2Fp%2Facme%2Fpayments%2Fclaims');
    expect(visibleText(element.querySelector('bt-banner'))).toBe('You were signed out after 12 hours Sign in again to go back to Claims map.');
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

  it('says baton is not answering and keeps the button off', async () => {
    const element = await render('/sign-in', {type: 'x/unavailable', title: 'unavailable', status: 503}, 503);
    expect(visibleText(element.querySelector('bt-banner'))).toBe('baton is not answering Your agents keep working. Try again in a moment.');
    expect(element.querySelector<HTMLButtonElement>('button.primary')!.disabled).toBe(true);
  });
});
