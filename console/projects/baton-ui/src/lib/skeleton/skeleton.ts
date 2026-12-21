import {Directive} from '@angular/core';

/**
 * Skeleton loading (DESIGN.md): the real parts at their real size in a skeleton tone, so nothing moves when the
 * data arrives. The region is busy, inert and hidden from screen readers; the page says "Loading the board…" once,
 * politely, in its header's context line.
 *
 * `<section class="region sessions" btSkeleton>` with the same cards and rows the page draws, filled with words
 * that stand in for the data.
 */
@Directive({
  selector: '[btSkeleton]',
  host: {class: 'skeleton', 'aria-busy': 'true', inert: '', 'aria-hidden': 'true'},
})
export class Skeleton {}
