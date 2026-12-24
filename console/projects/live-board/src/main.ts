import {bootstrapApplication} from '@angular/platform-browser';
import {LiveBoardApp} from './app/live-board';
import {boardConfig} from './app/board.config';

bootstrapApplication(LiveBoardApp, boardConfig).catch((error: unknown) => console.error(error));
