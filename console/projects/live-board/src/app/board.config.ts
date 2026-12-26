import {ApplicationConfig, provideAppInitializer, provideBrowserGlobalErrorListeners} from '@angular/core';
import {ICONS, registerIcons} from 'baton-ui';

/** The board's providers: the bridge's transport (the parent frame) and the reader's time zone take their defaults. */
export const boardConfig: ApplicationConfig = {
  // The board is one script with its icons in it: they are registered before anything draws.
  providers: [provideBrowserGlobalErrorListeners(), provideAppInitializer(() => registerIcons(ICONS))],
};
