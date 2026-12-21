import {effect, inject} from '@angular/core';
import {Title} from '@angular/platform-browser';

/**
 * Names the browser tab after the record a page shows ("Refunds API · baton") once it has loaded (WCAG 2.4.2); until
 * then the route's own title stands. Call it from a component's constructor.
 */
export function pageTitle(name: () => string | null | undefined): void {
  const title = inject(Title);
  effect(() => {
    const value = name();
    if (value) title.setTitle(`${value} · baton`);
  });
}
