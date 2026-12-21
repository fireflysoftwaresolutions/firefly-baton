import {provideHttpClient, withInterceptors} from '@angular/common/http';
import {HttpTestingController, provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {provideRouter, type ActivatedRouteSnapshot, type RouterStateSnapshot} from '@angular/router';
import type {Me, Meta} from 'baton-ui';
import {signedIn} from './app.routes';
import {ConsoleSession, sessionEndedInterceptor} from './core/session';

describe('signedIn', () => {
  beforeEach(() => {
    TestBed.configureTestingModule({providers: [provideRouter([]), provideHttpClient(withInterceptors([sessionEndedInterceptor])), provideHttpClientTesting()]});
  });

  it('sets the server clock before it reads the reader, so the idle end is measured on the server clock', async () => {
    const http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(ConsoleSession);
    const serverTime = new Date(Date.now() - 8 * 3600_000);
    const guard = TestBed.runInInjectionContext(() => signedIn({} as ActivatedRouteSnapshot, {url: '/board'} as RouterStateSnapshot)) as Promise<unknown>;
    http.expectOne('/v1/meta').flush({time: serverTime.toISOString()} as Meta);
    await new Promise((resolve) => setTimeout(resolve));
    const idleEnd = new Date(serverTime.getTime() + 15 * 60_000).toISOString();
    http.expectOne('/v1/me').flush({member: {display_name: 'Lea Park'}, principal: {kind: 'console', scopes: ['read'], session_idle_expires_at: idleEnd}, csrf_token: 'c'} as unknown as Me);
    expect(await guard).toBe(true);
    expect(Math.abs(session.meLoadedAt()! - serverTime.getTime())).toBeLessThan(5_000);
  });

  it('still reads the reader when the service information does not load', async () => {
    const http = TestBed.inject(HttpTestingController);
    const guard = TestBed.runInInjectionContext(() => signedIn({} as ActivatedRouteSnapshot, {url: '/board'} as RouterStateSnapshot)) as Promise<unknown>;
    http.expectOne('/v1/meta').flush({type: 'x/unavailable', status: 503, title: 'unavailable'}, {status: 503, statusText: 'Unavailable'});
    await new Promise((resolve) => setTimeout(resolve));
    http.expectOne('/v1/me').flush({member: {display_name: 'Lea Park'}, principal: {kind: 'console', scopes: ['read']}, csrf_token: 'c'} as unknown as Me);
    expect(await guard).toBe(true);
  });
});
