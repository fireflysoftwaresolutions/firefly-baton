import {Component, ElementRef, TemplateRef, computed, contentChild, inject, input, output} from '@angular/core';
import {NgTemplateOutlet} from '@angular/common';
import type {TraceNode, TracePage} from '../api';
import {StateChip} from '../state-chip/state-chip';
import {chipFor, trustChip} from '../state-chip/state-map';
import {count} from '../text/words';
import {OutlineEntry, TraceDirection, buildOutline, nodeAnchor, traceTypeWord} from './outline';

/**
 * The trace as an outline (D43): the start node, then each linked record with the link in plain words before
 * it ("produced by, Activity, Split the refund handler, succeeded"). Each node offers "Trace from here" and
 * "Details". A node reached twice shows once, then "shown above", a link that moves focus to the first. A session the
 * reader may not read (restricted) shows its generic label and the page's own content in place of its details.
 */
@Component({
  selector: 'bt-trace-outline',
  imports: [NgTemplateOutlet, StateChip],
  templateUrl: './trace-outline.html',
  styleUrl: './trace-outline.css',
})
export class TraceOutline {
  readonly page = input.required<TracePage>();
  readonly direction = input<TraceDirection>('both');
  /** Links deeper than this are left out (the page may have looked one link further, to count them). */
  readonly maxDepth = input(5);
  /** The console URL that starts a trace from a node, for "Trace from here". */
  readonly traceHref = input.required<(ref: string) => string>();
  readonly follow = output<string>();
  readonly details = output<TraceNode>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  /** What shows under a restricted session node (another member's, ended over 24 hours ago): the page's copy. */
  protected readonly restrictedTemplate = contentChild<TemplateRef<{$implicit: TraceNode}>>('restricted');
  protected readonly root = computed(() => buildOutline(this.page(), this.direction(), this.maxDepth()));
  protected readonly anchor = nodeAnchor;
  protected readonly typeWord = traceTypeWord;
  protected readonly chip = (node: TraceNode) => chipFor(node.type, node.state);
  protected readonly trust = (node: TraceNode) => (node.unattributed ? null : trustChip(node.attribution?.trust));
  protected readonly hiddenText = (amount: number) => `${count(amount, 'linked record')} in a project you cannot see`;

  protected onFollow(event: MouseEvent, ref: string): void {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    this.follow.emit(ref);
  }

  protected showFirst(event: MouseEvent, entry: OutlineEntry & {kind: 'repeat'}): void {
    event.preventDefault();
    const target = (this.host.nativeElement as HTMLElement).querySelector<HTMLElement>(`[data-key="${entry.firstKey}"]`);
    history.replaceState(history.state, '', `${location.pathname}${location.search}#${target?.id ?? ''}`);
    target?.focus();
    target?.scrollIntoView({block: 'center'});
  }
}
