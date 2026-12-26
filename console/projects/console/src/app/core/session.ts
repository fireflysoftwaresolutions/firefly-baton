import {HttpClient, HttpInterceptorFn} from '@angular/common/http';
import {Injectable, InjectionToken, computed, inject, signal} from '@angular/core';
import {Router} from '@angular/router';
import {Observable, catchError, firstValueFrom, map, tap, throwError} from 'rxjs';
import {Clock, type Me, type Member, type Meta} from 'baton-ui/core';
import {ApiError, toApiError} from './api';
import {Preferences} from './preferences';

const MUTATING = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

/** Leaves the console for a server page (the BFF's sign-in); tests replace it. */
export const LEAVE_CONSOLE = new InjectionToken<(url: string) => void>('LEAVE_CONSOLE', {
  factory: () => (url: string) => window.location.assign(url),
});

/** Paths the console may return to after signing in: its own routes only, never another origin. */
export function safeReturnPath(path: string | null | undefined): string {
  if (!path || !path.startsWith('/') || path.startsWith('//') || path.startsWith('/\\')) return '/inbox';
  if (path.startsWith('/sign-in') || path.startsWith('/auth/')) return '/inbox';
  return path.slice(0, 500);
}

/**
 * The time zone the console writes times in (console.md, Times): the member's own, else the organization's, else the
 * browser's, so a reader travelling, or a browser left on UTC, still sees their working day's times.
 */
export function readerTimeZone(me: Pick<Me, 'member' | 'organization'> | null | undefined): string {
  return me?.member?.time_zone || me?.organization?.time_zone || Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/**
 * The reader's console session: who they are (GET /v1/me), the CSRF token the BFF issued for it, and the way back
 * to sign-in. The browser holds only the HttpOnly cookie; nothing here is stored (C-FE-06).
 */
/**
 * The reader of a console session. A console sign-in is always a person, so its member is never null; GET /v1/me
 * answers null only for a service account's token (principal.kind service), which never holds a console cookie.
 */
export type ConsoleReader = Me & {readonly member: Member};

@Injectable({providedIn: 'root'})
export class ConsoleSession {
  private readonly http = inject(HttpClient);
  private readonly router = inject(Router);
  private readonly clock = inject(Clock);
  private readonly leave = inject(LEAVE_CONSOLE);
  private readonly preferences = inject(Preferences);
  private readonly current = signal<ConsoleReader | null>(null);
  private readonly service = signal<Meta | null>(null);
  readonly me = this.current.asReadonly();
  readonly meta = this.service.asReadonly();
  readonly csrf = computed(() => this.current()?.csrf_token ?? null);
  readonly isAdmin = computed(() => this.current()?.member.org_role === 'admin');
  readonly isAuditor = computed(() => this.current()?.member.org_role === 'auditor');
  /** Privileged actions need a sign-in under 15 minutes old (ADR 0024): until `admin_until`, then step-up. */
  readonly freshForAdmin = computed(() => {
    const until = this.current()?.principal.admin_until;
    return !!until && new Date(until).getTime() > this.clock.now().getTime();
  });
  /** Writes that need a recent sign-in but not the admin role, such as a maintainer's policy change (ADR 0043). */
  readonly freshSignIn = computed(() => {
    const until = this.current()?.principal.recent_sign_in_until ?? this.current()?.principal.admin_until;
    return !!until && new Date(until).getTime() > this.clock.now().getTime();
  });
  /** When the reader signed in at the identity provider; the console session ends 12 hours later (ADR 0009). */
  readonly signedInAt = computed(() => {
    const at = this.current()?.principal.signed_in_at;
    return at ? new Date(at) : null;
  });
  /** When the console last sent baton a request, for the idle end (server clock); 0 until the first one. */
  readonly lastRequest = signal(0);
  /** When the current GET /v1/me answer arrived (server clock). */
  readonly meLoadedAt = signal<number | null>(null);
  private loading: Promise<ConsoleReader | null> | null = null;

  /** Loads the reader once; null when signed out (401) or not a person. Other failures reach the caller. */
  load(force = false): Promise<ConsoleReader | null> {
    if (this.loading && !force) return this.loading;
    this.loading = firstValueFrom(
      this.http.get<Me>('/v1/me').pipe(
        map((me) => (me.member ? (me as ConsoleReader) : null)),
        tap((me) => {
          this.current.set(me);
          this.meLoadedAt.set(this.clock.now().getTime());
        }),
        catchError((error: unknown) => {
          const failure = toApiError(error);
          if (failure.status === 401) {
            this.current.set(null);
            return [null];
          }
          this.loading = null;
          return throwError(() => failure);
        }),
      ),
    );
    return this.loading;
  }

  private metaLoading: Promise<Meta | null> | null = null;

  /**
   * The service information once per page load, null when it does not load (then a later call tries again). The
   * sign-in guard waits for it before GET /v1/me, so the server clock is set before the idle end is measured on it.
   */
  ensureMeta(): Promise<Meta | null> {
    this.metaLoading ??= firstValueFrom(this.loadMeta()).catch(() => {
      this.metaLoading = null;
      return null;
    });
    return this.metaLoading;
  }

  /**
   * Service information without signing in (GET /v1/meta); it also sets the server clock. With an organization's
   * slug (the sign-in page's ?org=), auth.organization_provider names that organization's provider when it is on.
   */
  loadMeta(organization?: string | null): Observable<Meta> {
    const sent = Date.now();
    const options = organization ? {params: {organization}} : {};
    return this.http.get<Meta>('/v1/meta', options).pipe(
      tap((meta) => {
        this.service.set(meta);
        const received = Date.now();
        this.clock.syncWithServer(new Date(meta.time), new Date((sent + received) / 2));
      }),
      catchError((error: unknown) => throwError(() => toApiError(error))),
    );
  }

  /**
   * Starts the OIDC sign-in at the BFF; the browser leaves the console and comes back to `returnTo`. `stepUp` asks
   * the provider for a new sign-in even when its own session is still open, for privileged actions (ADR 0024).
   */
  signIn(returnTo: string, stepUp = false): void {
    const target = `/auth/login?${stepUp ? 'step_up=true&' : ''}return_to=${encodeURIComponent(safeReturnPath(returnTo))}`;
    this.leave(target);
  }

  /** Leaves the console for one of the BFF's sign-in addresses (`/auth/login?…`), built by the sign-in page. */
  leaveTo(url: string): void {
    if (url.startsWith('/auth/login?')) this.leave(url);
  }

  /** Ends the session at the server, then shows the sign-in page. */
  async signOut(): Promise<void> {
    try {
      await firstValueFrom(this.http.post('/auth/logout', null));
    } catch {
      // Signed out already, or baton is unreachable: the sign-in page says what to do either way.
    }
    this.current.set(null);
    this.loading = null;
    // The next person on this browser starts without this reader's place and project names.
    this.preferences.forgetPlace();
    await this.router.navigate(['/sign-in'], {queryParams: {signed_out: 1}});
  }

  /** The session ended while the page was open: sign-in, then back to where the reader was. */
  async expired(why: 'absolute' | 'idle' | 'unknown' = 'unknown'): Promise<void> {
    this.current.set(null);
    this.loading = null;
    const returnTo = this.router.url;
    if (returnTo.startsWith('/sign-in')) return;
    await this.router.navigate(['/sign-in'], {queryParams: {ended: why, return_to: returnTo}});
  }
}

/** Echoes the CSRF token in `X-Baton-CSRF` on every mutating call to baton (ADR 0009). */
export const csrfInterceptor: HttpInterceptorFn = (request, next) => {
  if (!MUTATING.has(request.method) || /^https?:\/\//i.test(request.url)) return next(request);
  const token = inject(ConsoleSession).csrf();
  return next(token ? request.clone({setHeaders: {'X-Baton-CSRF': token}}) : request);
};

/** Sends the reader to sign-in when baton says the session ended, wherever the page was. */
export const sessionEndedInterceptor: HttpInterceptorFn = (request, next) => {
  const session = inject(ConsoleSession);
  if (!request.url.startsWith('/v1/meta')) session.lastRequest.set(inject(Clock).now().getTime());
  return next(request).pipe(
    catchError((error: unknown) => {
      const failure: ApiError = toApiError(error);
      const slug = failure.problem?.type.split('/').pop();
      // A pending sign-in that ran out (/auth/organizations) has no console session to end: its page says so itself.
      const ended = failure.status === 401 && request.url !== '/v1/me' && !request.url.startsWith('/auth/') && (slug === 'unauthorized' || slug === 'token-expired' || !failure.problem);
      if (ended) void session.expired();
      return throwError(() => error);
    }),
  );
};
