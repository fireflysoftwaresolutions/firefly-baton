import {Component, inject} from '@angular/core';
import {LiveAnnouncer} from './live-announcer';

/** Renders the LiveAnnouncer's polite region. Place it once, in the shell. */
@Component({
  selector: 'bt-live-region',
  template: `<div class="vh" aria-live="polite" aria-atomic="true">{{ announcer.message() }}</div>`,
})
export class LiveRegion {
  protected readonly announcer = inject(LiveAnnouncer);
}
