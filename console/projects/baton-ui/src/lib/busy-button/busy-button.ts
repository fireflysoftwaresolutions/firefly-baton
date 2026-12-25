import {DestroyRef, Directive, ElementRef, inject, input} from '@angular/core';

/**
 * A button that works while its request runs. A disabled button drops keyboard focus to the page, so the person
 * loses her place, during the request and after a failure that leaves the button where it was. While `btBusy` is
 * true the button is aria-disabled and aria-busy instead: it keeps focus and looks disabled (system.css), and a press
 * sends nothing, whether by Enter, Space or the pointer, or by Enter in a field of its form for a submit button.
 */
@Directive({
  selector: 'button[btBusy]',
  host: {
    '[attr.aria-disabled]': 'busy() ? "true" : null',
    '[attr.aria-busy]': 'busy() ? "true" : null',
  },
})
export class BusyButton {
  readonly busy = input(false, {alias: 'btBusy'});

  constructor() {
    const button = inject<ElementRef<HTMLButtonElement>>(ElementRef).nativeElement;
    // A capturing listener on the button runs before the page's own click listeners on it; canceling the click also
    // cancels the form submission a submit button's press, or Enter in one of the form's fields, would start.
    const ignore = (event: Event) => {
      if (!this.busy()) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    };
    button.addEventListener('click', ignore, {capture: true});
    inject(DestroyRef).onDestroy(() => button.removeEventListener('click', ignore, {capture: true}));
  }
}
