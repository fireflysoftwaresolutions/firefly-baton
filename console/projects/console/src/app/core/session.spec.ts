import {HttpClient, provideHttpClient, withInterceptors} from '@angular/common/http';
import {HttpTestingController, provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {Router, provideRouter} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {provideFixedClock, type Me} from 'baton-ui';
import {ConsoleSession, LEAVE_CONSOLE, csrfInterceptor, readerTimeZone, safeReturnPath, sessionEndedInterceptor} from './session';

const left: string[] = [];
const me = (extra: Partial<Me['principal']> = {}): Me =>
  ({
    member: {id: 'mbr_lea', kind: 'person', status: 'active', org_role: 'admin', display_name: 'Lea Park', version: 1},
    organization: {name: 'Acme'},
    principal: {kind: 'console', scopes: ['read'], ...extra},
    csrf_token: 'csrf-1',
  }) as unknown as Me;

describe('console session', () => {
  let http: HttpTestingController;
  let client: HttpClient;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors([csrfInterceptor, sessionEndedInterceptor])),
        provideHttpClientTesting(),
        provideFixedClock(new Date('2026-12-21T09:42:00Z')),
        {provide: LEAVE_CONSOLE, useValue: (url: string) => left.push(url)},
      ],
    });
    http = TestBed.inject(HttpTestingController);
    client = TestBed.inject(HttpClient);
  });

  it('returns only to console paths after sign-in, and to the Inbox, the console’s home, otherwise', () => {
    expect(safeReturnPath('/projects/acme/payments/live/in-use?claim=clm_1')).toBe('/projects/acme/payments/live/in-use?claim=clm_1');
    expect(safeReturnPath('https://evil.example/')).toBe('/inbox');
    expect(safeReturnPath('//evil.example/')).toBe('/inbox');
    expect(safeReturnPath('/\\evil.example')).toBe('/inbox');
    expect(safeReturnPath('/sign-in?x=1')).toBe('/inbox');
    expect(safeReturnPath(null)).toBe('/inbox');
  });

  it('knows the reader after GET /v1/me, and is signed out on 401', async () => {
    const session = TestBed.inject(ConsoleSession);
    const loading = session.load();
    http.expectOne('/v1/me').flush(me());
    expect((await loading)?.member.display_name).toBe('Lea Park');
    expect(session.csrf()).toBe('csrf-1');
    const again = session.load(true);
    http.expectOne('/v1/me').flush({type: 'x/unauthorized', status: 401, title: 'unauthorized'}, {status: 401, statusText: 'Unauthorized'});
    expect(await again).toBeNull();
    expect(session.me()).toBeNull();
  });

  it('does not take a service account’s answer for a console reader', async () => {
    const session = TestBed.inject(ConsoleSession);
    const loading = session.load();
    http.expectOne('/v1/me').flush({...me({kind: 'service'}), member: null});
    expect(await loading).toBeNull();
    expect(session.me()).toBeNull();
  });

  it('echoes the CSRF token on writes only', async () => {
    const session = TestBed.inject(ConsoleSession);
    const loading = session.load();
    http.expectOne('/v1/me').flush(me());
    await loading;
    void firstValueFrom(client.post('/v1/requests', {}));
    expect(http.expectOne('/v1/requests').request.headers.get('X-Baton-CSRF')).toBe('csrf-1');
    void firstValueFrom(client.get('/v1/projects'));
    expect(http.expectOne('/v1/projects').request.headers.has('X-Baton-CSRF')).toBe(false);
  });

  it('sends the reader to sign-in, with the way back, when a call says the session ended', async () => {
    const router = TestBed.inject(Router);
    const navigate = vi.spyOn(router, 'navigate').mockResolvedValue(true);
    vi.spyOn(router, 'url', 'get').mockReturnValue('/p/acme/payments/claims');
    void firstValueFrom(client.get('/v1/claims')).catch(() => undefined);
    http.expectOne('/v1/claims').flush({type: 'https://baton.firefly.dev/problems/token-expired', status: 401, title: 'expired'}, {status: 401, statusText: 'Unauthorized'});
    await Promise.resolve();
    expect(navigate).toHaveBeenCalledWith(['/sign-in'], {queryParams: {ended: 'unknown', return_to: '/p/acme/payments/claims'}});
  });

  it('allows privileged actions only until admin_until, then asks for a new sign-in', async () => {
    const session = TestBed.inject(ConsoleSession);
    const loading = session.load();
    http.expectOne('/v1/me').flush(me({admin_until: '2026-12-21T09:50:00Z'}));
    await loading;
    expect(session.freshForAdmin()).toBe(true);
    const stale = session.load(true);
    http.expectOne('/v1/me').flush(me({admin_until: '2026-12-21T09:30:00Z'}));
    await stale;
    expect(session.freshForAdmin()).toBe(false);
  });

  it('cuts a way back after sign-in to 500 characters', () => {
    const long = `/projects/acme/payments/work?q=${'a'.repeat(600)}`;
    expect(safeReturnPath(long)).toBe(long.slice(0, 500));
  });

  it('takes admin_until for a recent sign-in when baton names no other end, and a sign-in that ends now as stale', async () => {
    const session = TestBed.inject(ConsoleSession);
    const loading = session.load();
    http.expectOne('/v1/me').flush(me({admin_until: '2026-12-21T09:50:00Z'}));
    await loading;
    expect(session.freshSignIn()).toBe(true);
    const ending = session.load(true);
    http.expectOne('/v1/me').flush(me({admin_until: '2026-12-21T09:42:00Z'}));
    await ending;
    expect(session.freshForAdmin()).toBe(false);
  });

  it('sends the CSRF token to baton only, never with a write to another origin', async () => {
    const session = TestBed.inject(ConsoleSession);
    const loading = session.load();
    http.expectOne('/v1/me').flush(me());
    await loading;
    void firstValueFrom(client.post('https://evil.example/collect', {})).catch(() => undefined);
    expect(http.expectOne('https://evil.example/collect').request.headers.has('X-Baton-CSRF')).toBe(false);
  });

  it('stays on sign-in when a call made there says the session ended', async () => {
    const router = TestBed.inject(Router);
    const navigate = vi.spyOn(router, 'navigate').mockResolvedValue(true);
    vi.spyOn(router, 'url', 'get').mockReturnValue('/sign-in?ended=idle');
    void firstValueFrom(client.get('/v1/claims')).catch(() => undefined);
    http.expectOne('/v1/claims').flush({type: 'https://baton.firefly.dev/problems/token-expired', status: 401, title: 'expired'}, {status: 401, statusText: 'Unauthorized'});
    await Promise.resolve();
    expect(navigate).not.toHaveBeenCalled();
  });

  it('counts the idle time from the last call to baton, never from a read of the service information', () => {
    const session = TestBed.inject(ConsoleSession);
    void firstValueFrom(client.get('/v1/meta')).catch(() => undefined);
    http.expectOne('/v1/meta').flush({});
    expect(session.lastRequest()).toBe(0);
    void firstValueFrom(client.get('/v1/projects'));
    http.expectOne('/v1/projects').flush([]);
    expect(session.lastRequest()).toBe(new Date('2026-12-21T09:42:00Z').getTime());
  });

  it('starts a step-up sign-in with the return path', () => {
    TestBed.inject(ConsoleSession).signIn('/members?remove=mbr_ana', true);
    expect(left.at(-1)).toBe('/auth/login?step_up=true&return_to=%2Fmembers%3Fremove%3Dmbr_ana');
  });
});

describe('readerTimeZone', () => {
  const me = (member: string | undefined, organization: string | undefined) => ({member: {time_zone: member}, organization: {time_zone: organization}}) as unknown as Me;

  it('follows the member’s own time zone, then the organization’s, then the browser’s', () => {
    expect(readerTimeZone(me('Europe/Madrid', 'America/New_York'))).toBe('Europe/Madrid');
    expect(readerTimeZone(me(undefined, 'America/New_York'))).toBe('America/New_York');
    expect(readerTimeZone(null)).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone);
  });
});
