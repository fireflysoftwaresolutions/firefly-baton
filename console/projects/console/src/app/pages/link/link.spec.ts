import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import type {MyIdentityLink} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {consoleProviders, http, leftTo, me, meta} from '../../../testing/console-testing';
import {LinkPage} from './link';

const ID = 'lnk_01jfb0q4z6x8n2m4k6h8g0f2da';
const link = (state: MyIdentityLink['state'] = 'open'): MyIdentityLink => ({
  id: ID,
  organization: {slug: 'acme', name: 'Acme'},
  provider: {id: 'idp_01jfb0q4z6x8n2m4k6h8g0f2d4', kind: 'entra_id', name: 'Acme Entra ID'},
  member: {id: 'mbr_lea', display_name: 'Lea Park'},
  state,
  expires_at: '2026-12-27T09:00:00Z',
});

async function render(reply: (request: TestRequest) => void, id = ID) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const fixture = TestBed.createComponent(LinkPage);
  fixture.componentRef.setInput('id', id);
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true)) reply(request);
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
  return {fixture, element: fixture.nativeElement as HTMLElement};
}

const signedOut = (request: TestRequest) => {
  if (request.request.url === '/v1/meta') request.flush(meta);
  else request.flush({type: 'https://baton.firefly.dev/problems/unauthorized', title: 'unauthorized', status: 401}, {status: 401, statusText: 'Unauthorized'});
};
const signedIn = (answerWith: MyIdentityLink | 404) => (request: TestRequest) => {
  const url = request.request.url;
  if (url === '/v1/meta') request.flush(meta);
  else if (url === '/v1/me') request.flush({...me('member'), principal: {...me('member').principal, signed_in_through: {id: null, kind: 'deployment', name: 'Acme ID'}, link_only: true}});
  else if (url === `/v1/me/identity-links/${ID}`) {
    if (answerWith === 404) request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    else request.flush(answerWith);
  } else if (url === `/v1/me/identity-links/${ID}:start`) request.flush({authorization_url: 'https://login.microsoftonline.com/0f6a3c52/oauth2/v2.0/authorize?state=s'});
};

describe('LinkPage', () => {
  it('asks the member to sign in the way they do today first, and comes back to the link', async () => {
    const {element} = await render(signedOut);
    expect(visibleText(element.querySelector('h1'))).toBe('Move your sign-in');
    expect([...element.querySelectorAll('ol.steps li')].map((step) => visibleText(step))).toEqual(['Sign in the way you do today', 'Sign in with your organization’s provider']);
    await userEvent.click(element.querySelector<HTMLButtonElement>('button.primary')!);
    expect(leftTo.at(-1)).toBe(`/auth/login?link=${ID}&return_to=%2Flink%2F${ID}`);
    await expectNoAxeViolations(element);
  });

  it('keeps the link’s organization of ?org= on the sign-in, so the callback signs in there even when the chooser leaves it out (AC-525)', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const fixture = TestBed.createComponent(LinkPage);
    fixture.componentRef.setInput('id', ID);
    fixture.componentRef.setInput('org', 'acme');
    for (let round = 0; round < 6; round++) {
      for (const request of http().match(() => true)) signedOut(request);
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
    await userEvent.click((fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('button.primary')!);
    expect(leftTo.at(-1)).toBe(`/auth/login?link=${ID}&organization=acme&return_to=%2Flink%2F${ID}`);
  });

  it('then signs in through the provider to link that account, naming who and what moves', async () => {
    const posts: string[] = [];
    const reply = (request: TestRequest) => {
      if (request.request.method === 'POST') posts.push(request.request.url);
      signedIn(link())(request);
    };
    const {fixture, element} = await render(reply);
    expect(visibleText(element.querySelector('h1'))).toBe('Sign in with Acme Entra ID');
    expect(visibleText(element.querySelector('.lead'))).toBe('You signed in as Lea Park with Acme ID. Now sign in with Acme Entra ID, with your own Acme account: baton links it to you, with your work, devices and agents.');
    expect(visibleText(element.querySelector('ol.steps li.done'))).toBe('Signed in with Acme ID');
    await userEvent.click(element.querySelector<HTMLButtonElement>('button.primary')!);
    for (let round = 0; round < 3; round++) {
      for (const request of http().match(() => true)) reply(request);
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
    expect(posts).toEqual([`/v1/me/identity-links/${ID}:start`]);
    expect(leftTo.at(-1)).toBe('https://login.microsoftonline.com/0f6a3c52/oauth2/v2.0/authorize?state=s');
    await expectNoAxeViolations(element);
  });

  it('says a link of someone else is not for this reader, and offers to sign out', async () => {
    const {element} = await render(signedIn(404));
    expect(visibleText(element.querySelector('h1'))).toBe('This link is not for you');
    expect([...element.querySelectorAll('button')].map((button) => visibleText(button))).toEqual(['Sign out']);
  });

  it('says a used link moved the sign-in already, and an expired one to ask for a new one', async () => {
    expect(visibleText((await render(signedIn(link('used')))).element.querySelector('h1'))).toBe('Your sign-in already moved');
    TestBed.resetTestingModule();
    const expired = (await render(signedIn(link('expired')))).element;
    expect(visibleText(expired.querySelector('h1'))).toBe('This link ran out');
    expect(visibleText(expired.querySelector('.lead'))).toBe('It ended on Dec 27. Ask an Acme admin for a new one.');
  });
});
