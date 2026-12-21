import {ApplicationConfig, provideBrowserGlobalErrorListeners} from '@angular/core';
import {provideHttpClient, withFetch, withInterceptors, withNoXsrfProtection} from '@angular/common/http';
import {provideRouter, withComponentInputBinding, withInMemoryScrolling, withRouterConfig} from '@angular/router';
import {routes} from './app.routes';
import {readOnlyInterceptor} from './core/read-only';
import {csrfInterceptor, sessionEndedInterceptor} from './core/session';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideRouter(
      routes,
      withComponentInputBinding(),
      withInMemoryScrolling({anchorScrolling: 'enabled', scrollPositionRestoration: 'enabled'}),
      withRouterConfig({paramsInheritanceStrategy: 'always'}),
    ),
    // baton's BFF has its own double-submit header (X-Baton-CSRF), set by csrfInterceptor; Angular's XSRF-TOKEN
    // cookie convention is not used.
    provideHttpClient(withFetch(), withNoXsrfProtection(), withInterceptors([csrfInterceptor, sessionEndedInterceptor, readOnlyInterceptor])),
  ],
};
