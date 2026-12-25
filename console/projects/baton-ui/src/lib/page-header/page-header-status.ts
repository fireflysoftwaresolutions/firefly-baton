import {InjectionToken, type Type} from '@angular/core';

/**
 * What the page header shows under its context line on phones (console.md, the shell): the console provides its
 * connection status, which leaves the header below 760 px. It lives apart from the header, so the app's providers
 * name it without loading the header with the app's first files.
 */
export const PAGE_HEADER_STATUS = new InjectionToken<Type<unknown>>('PAGE_HEADER_STATUS');
