// Providers and fakes for the console's component tests: HTTP answered by HttpTestingController, a fixed clock,
// and a live stream that tests drive by hand. Test code only.
import {provideHttpClient, withInterceptors} from '@angular/common/http';
import {HttpTestingController, provideHttpClientTesting} from '@angular/common/http/testing';
import {EnvironmentProviders, Provider} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {provideRouter, type Routes} from '@angular/router';
import {provideFixedClock, type Me, type Meta, type Project} from 'baton-ui';
import {EVENT_SOURCES} from '../app/core/live-stream';
import {readOnlyInterceptor} from '../app/core/read-only';
import {LEAVE_CONSOLE, csrfInterceptor, sessionEndedInterceptor} from '../app/core/session';

export class FakeEventSource extends EventTarget {
  static last: FakeEventSource | null = null;
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) {
    super();
    FakeEventSource.last = this;
  }
  open(): void {
    this.readyState = 1;
    this.onopen?.();
  }
  fail(): void {
    this.readyState = 0;
    this.onerror?.();
  }
  send(type: string, data: unknown = {}): void {
    this.dispatchEvent(new MessageEvent(`io.firefly.baton.${type}`, {data: JSON.stringify(data)}));
  }
  close(): void {
    this.readyState = 2;
  }
}

/** URLs the console tried to leave to (the BFF's sign-in). */
export const leftTo: string[] = [];

export function consoleProviders(routes: Routes = []): (Provider | EnvironmentProviders)[] {
  return [
    provideRouter(routes),
    provideHttpClient(withInterceptors([csrfInterceptor, sessionEndedInterceptor, readOnlyInterceptor])),
    provideHttpClientTesting(),
    provideFixedClock(new Date('2026-12-21T09:42:05Z')),
    {provide: EVENT_SOURCES, useValue: (url: string) => new FakeEventSource(url) as unknown as EventSource},
    {provide: LEAVE_CONSOLE, useValue: (url: string) => leftTo.push(url)},
  ];
}

export function http(): HttpTestingController {
  return TestBed.inject(HttpTestingController);
}

/** Answers every open request whose URL starts with `path` (the query is not compared). */
export function answer(path: string, body: unknown, status = 200): number {
  const open = http().match((request) => request.url === path || request.urlWithParams.startsWith(`${path}?`));
  for (const request of open) request.flush(body as object, {status, statusText: status === 200 ? 'OK' : 'Error'});
  return open.length;
}

export const meta: Meta = {
  service: 'firefly-baton',
  version: '26.12.0',
  api_versions: ['v1'],
  time: '2026-12-21T09:42:05Z',
  organization: {name: 'Acme', slug: 'acme'},
  auth: {device_authorization_endpoint: '/v1/auth/device/code', identity_provider_name: 'Acme ID'},
  limits: {patterns_per_claim: 32, paths_per_check: 500},
};

export function me(role: 'admin' | 'auditor' | 'member' = 'admin'): Me {
  return {
    member: {id: 'mbr_lea', kind: 'person', status: 'active', org_role: role, display_name: 'Lea Park', version: 1},
    organization: {
      id: 'org_acme',
      slug: 'acme',
      name: 'Acme',
      default_team: 'team_payments',
      retention_months: 13,
      legal_hold: false,
      stale_end_minutes: 60,
      surfaces: {claude_connectors: true, chatgpt_app: false, api_tokens: true},
      version: 1,
    },
    principal: {kind: 'console', scopes: ['read'], session_expires_at: '2026-12-21T19:42:05Z', session_idle_expires_at: '2026-12-21T17:42:05Z'},
    csrf_token: 'csrf-test',
  };
}

export function project(key: string, name: string, extra: Partial<Project> = {}): Project {
  return {
    id: `prj_${name.toLowerCase()}`,
    key,
    name,
    team: {id: 'team_payments', name: 'Payments'},
    visibility: 'organization',
    status: 'active',
    priority: 'normal',
    tags: [],
    your_role: 'maintainer',
    version: 1,
    ...extra,
  };
}
