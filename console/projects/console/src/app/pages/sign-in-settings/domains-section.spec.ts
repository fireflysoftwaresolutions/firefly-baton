import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {firstValueFrom} from 'rxjs';
import {userEvent} from 'vitest/browser';
import type {SignInSettings, VerifiedDomain} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {DomainsSection} from './domains-section';
import {SignInChanges} from './sign-in-changes';

const domain = (extra: Partial<VerifiedDomain> = {}): VerifiedDomain => ({
  id: 'dom_01jfb0q4z6x8n2m4k6h8g0f2d4',
  domain: 'acme.example',
  status: 'pending',
  join: false,
  record: {type: 'TXT', name: '_baton-challenge.acme.example', value: 'baton-domain-verification=4Yq8m2Rk7Tz1Lw9Hc3Vb6Nd0Pf5Xs8Ja2Ge7Uo4Ki1'},
  created_at: '2026-12-21T09:00:00Z',
  version: 1,
  ...extra,
});

const settings = (domains: VerifiedDomain[]): SignInSettings => ({
  policy: {required: false, break_glass_admins: [], suspend_after_days: 7, version: 1, required_since: null},
  provider: null,
  deployment_provider: {id: null, kind: 'deployment', name: 'Acme ID'},
  domains,
  callback_uri: 'https://baton.acme.example/auth/callback',
  notices: [],
  version: 1,
});

@Component({
  imports: [DomainsSection],
  providers: [SignInChanges],
  template: `<bt-sign-in-domains [settings]="settings()" />`,
})
class Host {
  readonly settings = signal(settings([domain()]));
}

async function render(domains: VerifiedDomain[]) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('admin'));
  await signedIn;
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.settings.set(settings(domains));
  await fixture.whenStable();
  const changes = fixture.debugElement.injector.get(SignInChanges);
  return {fixture, element: fixture.nativeElement as HTMLElement, changes};
}

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve));
  await fixture.whenStable();
}

const button = (element: Element, name: string) => [...element.querySelectorAll<HTMLButtonElement>('button')].find((one) => visibleText(one) === name || one.getAttribute('aria-label') === name);

describe('DomainsSection', () => {
  it('shows the TXT record a domain waits for, with each part to copy', async () => {
    const {element} = await render([domain()]);
    const row = element.querySelector('.domain')!;
    expect(visibleText(row.querySelector('.domain-name'))).toBe('acme.example');
    expect(visibleText(row.querySelector('bt-state-chip'))).toBe('Waiting for the record');
    expect(visibleText(row.querySelector('.domain-why'))).toBe('Add this TXT record at your DNS host, then press Verify.');
    expect([...row.querySelectorAll('.record dt')].map((term) => visibleText(term))).toEqual(['Type', 'Name', 'Value']);
    expect([...row.querySelectorAll('.record code')].map((value) => value.textContent)).toEqual(['_baton-challenge.acme.example', 'baton-domain-verification=4Yq8m2Rk7Tz1Lw9Hc3Vb6Nd0Pf5Xs8Ja2Ge7Uo4Ki1']);
    expect(button(row, 'Copy the record’s name')).toBeTruthy();
    expect(button(row, 'Copy the record’s value')).toBeTruthy();
    await expectNoAxeViolations(element);
  });

  it('says in the row why Verify found nothing, and changes nothing', async () => {
    const {fixture, element, changes} = await render([domain()]);
    await userEvent.click(button(element, 'Verify acme.example')!);
    const lookup = http().expectOne('/v1/organization/domains/dom_01jfb0q4z6x8n2m4k6h8g0f2d4:verify');
    expect(lookup.request.method).toBe('POST');
    lookup.flush({type: 'https://baton.firefly.dev/problems/domain-unverified', title: 'domain unverified', status: 422}, {status: 422, statusText: 'Unprocessable'});
    await settle(fixture);
    expect(visibleText(element.querySelector('.domain [role="alert"]'))).toBe('baton found no TXT record at _baton-challenge.acme.example yet. DNS changes can take an hour to show; try again later.');
    expect(changes.saved()).toBe(0);
  });

  it('tells a domain verified for another organization without naming it', async () => {
    const {fixture, element} = await render([domain()]);
    await userEvent.click(button(element, 'Verify acme.example')!);
    http()
      .expectOne('/v1/organization/domains/dom_01jfb0q4z6x8n2m4k6h8g0f2d4:verify')
      .flush({type: 'https://baton.firefly.dev/problems/domain-taken', title: 'domain taken', status: 409}, {status: 409, statusText: 'Conflict'});
    await settle(fixture);
    expect(visibleText(element.querySelector('.domain [role="alert"]'))).toBe('This domain cannot be verified for Acme.');
  });

  it('says when a failing domain lapses, and that a lapsed one no longer routes anyone', async () => {
    const {element} = await render([
      domain({status: 'failing', verified_at: '2026-12-01T09:00:00Z', failing_since: '2026-12-19T09:00:00Z'}),
      domain({id: 'dom_01jfb0q4z6x8n2m4k6h8g0f2d5', domain: 'lumen.example', status: 'lapsed', record: {type: 'TXT', name: '_baton-challenge.lumen.example', value: 'baton-domain-verification=x'}}),
    ]);
    const [failing, lapsed] = [...element.querySelectorAll('.domain .domain-why')].map((line) => visibleText(line));
    expect(failing).toBe('The daily check has not found the record since Dec 19. It lapses on Dec 26 unless the record is back.');
    expect(lapsed).toBe('It no longer sends anyone to the provider or lets anyone join. Add the record again, then press Verify.');
  });

  it('adds a domain with whether people may join, after the reason the dialog asks for', async () => {
    const {fixture, element, changes} = await render([]);
    await userEvent.type(element.querySelector('#sp-new-domain')!, 'Acme.Example');
    await userEvent.click(element.querySelector('#sp-new-join')!);
    await userEvent.click(button(element, 'Add the domain')!);
    await fixture.whenStable();
    const change = changes.asked()!;
    expect(change.heading).toBe('Add acme.example?');
    expect(change.consequences).toEqual([
      'baton gives you a TXT record to add at your DNS host; nothing changes until baton finds it.',
      'Once verified, anyone whose provider says their acme.example email is verified joins Acme as a member.',
    ]);
    const sent = firstValueFrom(change.send('Our people use acme.example addresses', 'key-1'));
    const request = http().expectOne('/v1/organization/domains');
    expect(request.request.body).toEqual({domain: 'acme.example', join: true, reason: 'Our people use acme.example addresses'});
    expect(request.request.headers.get('Idempotency-Key')).toBe('key-1');
    request.flush(domain({join: true}));
    await sent;
  });
});
