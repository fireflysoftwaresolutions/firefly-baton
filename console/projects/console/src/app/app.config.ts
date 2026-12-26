import {ApplicationConfig, inject, provideBrowserGlobalErrorListeners} from '@angular/core';
import {provideHttpClient, withFetch, withInterceptors, withNoXsrfProtection} from '@angular/common/http';
import {TitleStrategy, provideRouter, withComponentInputBinding, withInMemoryScrolling, withRouterConfig} from '@angular/router';
import {PAGE_HEADER_STATUS, READER_TIME_ZONE} from 'baton-ui/core';
import {routes} from './app.routes';
import {readOnlyInterceptor} from './core/read-only';
import {ConsoleSession, csrfInterceptor, readerTimeZone, sessionEndedInterceptor} from './core/session';
import {ConsoleTitles} from './core/page-title';
import {provideScreenScroll} from './core/screen-scroll';
import {LiveStatus} from './shell/live-status';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideRouter(
      routes,
      withComponentInputBinding(),
      // Anchors scroll here; the scroll between screens is the console's own (core/screen-scroll.ts).
      withInMemoryScrolling({anchorScrolling: 'enabled'}),
      withRouterConfig({paramsInheritanceStrategy: 'always'}),
    ),
    provideScreenScroll(),
    // Every tab names its screen and its place: Live · EU fee launch · baton.
    {provide: TitleStrategy, useExisting: ConsoleTitles},
    // Below 760 px the connection status leaves the header for a caption line under the page's context line.
    {provide: PAGE_HEADER_STATUS, useValue: LiveStatus},
    // Times follow the member's time zone, read once the sign-in guard has loaded the reader.
    {provide: READER_TIME_ZONE, useFactory: () => readerTimeZone(inject(ConsoleSession).me())},
    // baton's BFF has its own double-submit header (X-Baton-CSRF), set by csrfInterceptor; Angular's XSRF-TOKEN
    // cookie convention is not used.
    provideHttpClient(withFetch(), withNoXsrfProtection(), withInterceptors([csrfInterceptor, sessionEndedInterceptor, readOnlyInterceptor])),
  ],
};
