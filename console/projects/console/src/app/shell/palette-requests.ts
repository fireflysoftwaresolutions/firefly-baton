import {InjectionToken, signal, type WritableSignal} from '@angular/core';

/** Asks the palette to open: the header's search button and `/` write it, the palette (loaded when idle) reads it. */
export const PALETTE_REQUESTS = new InjectionToken<WritableSignal<number>>('PALETTE_REQUESTS', {factory: () => signal(0)});
