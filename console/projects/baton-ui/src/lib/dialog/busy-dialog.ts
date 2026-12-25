import {Directive, input} from '@angular/core';

/**
 * A modal dialog that stays open while baton answers the request it sent, so its outcome is seen in it. While
 * `btBusy` is true, Escape and the back gesture leave it open: `closedby="none"` makes it ignore close requests, and
 * where the browser has no `closedby` the close request is canceled. Canceling alone is not enough: a browser lets a
 * page cancel a close request only while the page has user activation to spend, and each canceled Escape spends it,
 * so the second Escape would close the dialog while baton works. Once baton answers, Escape closes it again.
 *
 * The cancel handler returns nothing: an Angular template handler that returns false cancels the event, so the
 * `busy() && $event.preventDefault()` form would cancel Escape when the dialog is not busy too.
 */
@Directive({
  selector: 'dialog[btBusy]',
  host: {
    '[attr.closedby]': 'busy() ? "none" : null',
    '(cancel)': 'hold($event)',
  },
})
export class BusyDialog {
  readonly busy = input(false, {alias: 'btBusy'});

  protected hold(event: Event): void {
    if (this.busy()) event.preventDefault();
  }
}
