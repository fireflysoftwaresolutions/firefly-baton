import {DOCUMENT} from '@angular/common';
import {InjectionToken, inject} from '@angular/core';

/** The cookie the sign-in callback sets with a pending sign-in, and again with each console session (D180). */
const CSRF_COOKIE = '__Host-baton_csrf';

/** One cookie's value from `document.cookie` ("a=1; b=2"), by its exact name; null when it is missing or empty. */
export function cookieValue(cookies: string, name: string): string | null {
  for (const part of cookies.split(';')) {
    const pair = part.trim();
    const equals = pair.indexOf('=');
    if (equals < 0 || pair.slice(0, equals) !== name) continue;
    const value = pair.slice(equals + 1);
    if (!value) return null;
    try {
      return decodeURIComponent(value);
    } catch {
      return value;
    }
  }
  return null;
}

/**
 * The CSRF token of a pending sign-in, read when the reader chooses an organization. Before that choice there is no
 * console session, so GET /v1/me has no `csrf_token` to echo: the console echoes the cookie itself, as the contract's
 * consoleCsrf scheme says. Tests provide their own.
 */
export const SIGN_IN_CSRF = new InjectionToken<() => string | null>('SIGN_IN_CSRF', {
  factory: () => {
    const document = inject(DOCUMENT);
    return () => cookieValue(document.cookie, CSRF_COOKIE);
  },
});
