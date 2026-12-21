import {Component, ElementRef, afterRenderEffect, computed, input, signal, viewChild} from '@angular/core';
import type {AuthoredText as AuthoredTextRecord} from '../api';
import {Time} from '../time/time';

/**
 * Another person's words, quoted with their author: "Ana Ruiz wrote at 10:02" above the text. Rendered as text
 * nodes only (never markup), `dir="auto"` for right-to-left text, line breaks kept, links not made clickable.
 * Long text folds after 6 lines behind "Show all".
 */
@Component({
  selector: 'bt-authored-text',
  imports: [Time],
  template: `
    <figure class="quote" [class.reading]="size() === 'reading'">
      <figcaption class="by">
        @if (caption(); as caption) {
          {{ caption }} ·
        }
        <bdi class="author">{{ author() }}</bdi> {{ verb() }}
        @if (at(); as at) {
          at <bt-time [at]="at" />
        }
      </figcaption>
      <blockquote class="text" dir="auto" [id]="textId" [class.folded]="folded()" #body>{{ text().text }}</blockquote>
      @if (overflows()) {
        <button type="button" class="btn quiet small fold" [attr.aria-expanded]="!folded()" [attr.aria-controls]="textId" (click)="folded.set(!folded())">
          {{ folded() ? 'Show all' : 'Show less' }}
        </button>
      }
    </figure>
  `,
  styles: `
    :host {
      display: block;
    }
    .quote {
      margin: 0;
      background: var(--canvas);
      border-radius: var(--radius-sm);
      padding: var(--space-3);
      display: grid;
      gap: 4px;
      justify-items: start;
    }
    .by {
      font: var(--type-small);
      color: var(--muted);
    }
    .author {
      font-weight: 600;
      color: var(--text);
    }
    .text {
      margin: 0;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      font: var(--type-body);
      justify-self: stretch;
    }
    .reading .text {
      font: var(--type-reading);
      max-width: var(--layout-reading-max);
    }
    .folded {
      display: -webkit-box;
      -webkit-box-orient: vertical;
      -webkit-line-clamp: 6;
      line-clamp: 6;
      overflow: hidden;
    }
    .fold {
      margin-left: calc(var(--space-3) * -1);
    }
  `,
})
export class AuthoredTextBlock {
  private static next = 0;
  readonly text = input.required<AuthoredTextRecord>();
  readonly at = input<string | null | undefined>(undefined);
  readonly size = input<'body' | 'reading'>('body');
  readonly verb = input('wrote');
  /** What the text is, before its author: "Reason", "Current state". */
  readonly caption = input<string | undefined>(undefined);

  protected readonly textId = `bt-authored-${AuthoredTextBlock.next++}`;
  protected readonly folded = signal(true);
  protected readonly overflows = signal(false);
  protected readonly author = computed(() => this.text().author?.display_name ?? 'Someone outside baton');
  private readonly body = viewChild.required<ElementRef<HTMLElement>>('body');

  constructor() {
    afterRenderEffect(() => {
      this.text();
      const element = this.body().nativeElement;
      if (this.folded()) this.overflows.set(element.scrollHeight > element.clientHeight + 1);
    });
  }
}
