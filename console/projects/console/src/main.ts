import {bootstrapApplication} from '@angular/platform-browser';
import {appConfig} from './app/app.config';
import {App} from './app/app';
import {loadIcons} from './app/core/icons';

// The icon table loads beside the first page from the start, while the sign-in check runs.
void loadIcons();

bootstrapApplication(App, appConfig).catch((error: unknown) => console.error(error));
