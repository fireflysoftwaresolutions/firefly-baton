import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {firstValueFrom} from 'rxjs';
import {userEvent} from 'vitest/browser';
import {LiveAnnouncer, type IdentityLink, type IdentityProvider, type Member} from 'baton-ui';
import {expectNoAxeViolations, spokenText, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {LinksSection} from './links-section';
import {SignInChanges} from './sign-in-changes';

const PROVIDER = 'idp_01jfb0q4z6x8n2m4k6h8g0f2d4';
const provider: IdentityProvider = {
  id: PROVIDER,
  kind: 'entra_id',
  name: 'Acme Entra ID',
  status: 'on',
  settings: {issuer: 'https://login.microsoftonline.com/t/v2.0', client_id: 'c', client_secret: {last4: 'Q7x2', set_at: '2026-12-01T09:00:00Z', ending: false}, groups_from: 'groups'},
  staged: null,
  last_test: null,
  callback_uri: 'https://baton.acme.example/auth/callback',
  created_at: '2026-12-01T09:00:00Z',
  version: 3,
};
const link = (id: string, name: string, state: IdentityLink['state'], extra: Partial<IdentityLink> = {}): IdentityLink => ({
  id,
  member: {id: `mbr_${name.split(' ')[0].toLowerCase()}`, display_name: name},
  provider: PROVIDER,
  state,
  url: `https://baton.acme.example/link/${id}`,
  created_by: {id: 'mbr_lea', display_name: 'Lea Park'},
  created_at: '2026-12-20T09:00:00Z',
  expires_at: '2026-12-27T09:00:00Z',
  ...extra,
});
const ANA = 'lnk_01jfb0q4z6x8n2m4k6h8g0f2da';
const person = (id: string, display_name: string): Member => ({id, kind: 'person', status: 'active', org_role: 'member', display_name, version: 1});

@Component({imports: [LinksSection], providers: [SignInChanges], template: `<bt-sign-in-links [provider]="provider" [members]="members" deployment="Acme ID" />`})
class Host {
  readonly provider = provider;
  readonly members = [person('mbr_ana', 'Ana Ruiz'), person('mbr_tom', 'Tom Nguyen')];
}

/** Renders the section over the links, a page per cursor when given pages: the first without one, then `c1`, `c2`… */
async function render(links: IdentityLink[] | IdentityLink[][], reads: string[] = []) {
  const pages = (links.length && Array.isArray(links[0]) ? links : [links]) as IdentityLink[][];
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('admin'));
  await signedIn;
  const fixture = TestBed.createComponent(Host);
  for (let round = 0; round < 4; round++) {
    await fixture.whenStable();
    for (const request of http().match((one) => one.url === '/v1/organization/identity-links')) {
      reads.push(request.request.urlWithParams);
      const page = Number(request.request.params.get('cursor')?.slice(1) ?? 0);
      request.flush({items: pages[page], next_cursor: page + 1 < pages.length ? `c${page + 1}` : null});
    }
    await new Promise((resolve) => setTimeout(resolve));
  }
  await fixture.whenStable();
  return {fixture, element: fixture.nativeElement as HTMLElement, changes: fixture.debugElement.injector.get(SignInChanges)};
}

const button = (element: Element, name: string) => [...element.querySelectorAll<HTMLButtonElement>('button')].find((one) => spokenText(one) === name);

describe('LinksSection', () => {
  it('lists each link with its person, its state and its end, and copies an open one', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => {
      writes.push(text);
    });
    const {fixture, element} = await render([link(ANA, 'Ana Ruiz', 'open'), link('lnk_01jfb0q4z6x8n2m4k6h8g0f2db', 'Tom Nguyen', 'used', {used_at: '2026-12-21T08:00:00Z'})]);
    const rows = [...element.querySelectorAll('.link-row')].map((row) => visibleText(row));
    expect(rows[0]).toContain('Ana Ruiz');
    expect(rows[0]).toContain('Open');
    expect(rows[0]).toContain('Works until Dec 27');
    expect(rows[1]).toContain('Used');
    expect(rows[1]).toContain('Moved today at 09:00');
    await userEvent.click(button(element, 'Copy link for Ana Ruiz')!);
    await fixture.whenStable();
    expect(writes).toEqual([`https://baton.acme.example/link/${ANA}?org=acme`]);
    expect(TestBed.inject(LiveAnnouncer).message()).toBe('Copied Ana Ruiz’s link. Send it to them.');
    expect(button(element, 'Copy link for Tom Nguyen')).toBeUndefined();
    await expectNoAxeViolations(element);
  });

  it('lists every link, page after page, not only the first page', async () => {
    const reads: string[] = [];
    const first = Array.from({length: 500}, (_, n) => link(`lnk_${String(n).padStart(26, '0')}`, `Member ${String(n).padStart(3, '0')}`, 'used', {used_at: '2026-12-21T08:00:00Z'}));
    const {element} = await render([first, [link(ANA, 'Zoe Adams', 'open')]], reads);
    expect(reads).toEqual(['/v1/organization/identity-links?limit=500', '/v1/organization/identity-links?limit=500&cursor=c1']);
    expect(element.querySelectorAll('.link-row').length).toBe(501);
    expect(button(element, 'Copy link for Zoe Adams')).toBeDefined();
  });

  it('creates links for everyone not moved yet, and says who was skipped and why', async () => {
    const {element, changes} = await render([]);
    await userEvent.click(button(element, 'Create links for everyone not moved yet')!);
    const change = changes.asked()!;
    expect(change.heading).toBe('Create a link for everyone not moved to Acme Entra ID yet?');
    const sent = firstValueFrom(change.send('Move everyone before we require Entra ID', 'key-4'));
    const post = http().expectOne('/v1/organization/identity-links');
    expect(post.request.body).toEqual({all_unlinked: true, reason: 'Move everyone before we require Entra ID'});
    post.flush({items: [link(ANA, 'Ana Ruiz', 'open')], skipped: [{member: {id: 'mbr_tom', display_name: 'Tom Nguyen'}, reason: 'has_open_link'}]});
    expect(change.done(await sent)).toBe('1 link created. Skipped Tom Nguyen, who has an open link. Copy each link and send it to its person.');
  });

  it('revokes an open link without a reason, since it only stops a link that was not used', async () => {
    const {element, changes} = await render([link(ANA, 'Ana Ruiz', 'open')]);
    await userEvent.click(button(element, 'Revoke… the link for Ana Ruiz')!);
    const change = changes.asked()!;
    expect(change.reason).toBe(false);
    expect(change.consequences).toEqual(['The link stops working. Ana Ruiz keeps signing in with Acme ID until you send a new one.']);
    const sent = firstValueFrom(change.send('', 'key-5'));
    const revoke = http().expectOne(`/v1/organization/identity-links/${ANA}:revoke`);
    // The dialog's one key: pressing Revoke twice in the same dialog revokes once.
    expect(revoke.request.headers.get('Idempotency-Key')).toBe('key-5');
    revoke.flush(link(ANA, 'Ana Ruiz', 'revoked'));
    await sent;
  });
});
