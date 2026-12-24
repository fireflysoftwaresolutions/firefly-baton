import {ChangeDetectionStrategy, Component, ElementRef, afterRenderEffect, input, signal, viewChild} from '@angular/core';
import type {AuthoredText} from 'baton-ui';

let next = 0;

/**
 * Another person's words on the board, as text nodes only (R38.14): quoted, isolated for right-to-left text, with
 * their author for screen readers, folded after a few lines behind "Show all", which opens them in place.
 */
@Component({
  selector: 'bt-said',
  template: `
    <p class="said" dir="auto" [id]="id" [class.folded]="folded()" [style.--lines]="lines()" #body>
      <span class="vh">{{ author() }} wrote: </span><bdi>“{{ text().text }}”</bdi>
    </p>
    @if (overflows()) {
      <button type="button" class="btn quiet fold" [attr.aria-expanded]="!folded()" [attr.aria-controls]="id" (click)="toggle()">{{ folded() ? 'Show all' : 'Show less' }}</button>
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `
    :host {
      display: grid;
      justify-items: start;
      gap: var(--space-1);
      min-width: 0;
    }
    .said {
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      justify-self: stretch;
    }
    .folded {
      display: -webkit-box;
      -webkit-box-orient: vertical;
      -webkit-line-clamp: var(--lines);
      line-clamp: var(--lines);
      overflow: hidden;
    }
    .fold {
      margin-left: calc(var(--space-3) * -1);
    }
  `,
})
export class Said {
  readonly text = input.required<AuthoredText>();
  readonly lines = input<2 | 3>(3);

  protected readonly id = `bt-said-${next++}`;
  protected readonly folded = signal(true);
  protected readonly overflows = signal(false);
  protected readonly author = () => this.text().author?.display_name ?? 'Someone outside baton';
  private readonly body = viewChild.required<ElementRef<HTMLElement>>('body');

  constructor() {
    afterRenderEffect(() => {
      this.text();
      const element = this.body().nativeElement;
      if (this.folded()) this.overflows.set(element.scrollHeight > element.clientHeight + 1);
    });
  }

  /** Opens or folds the text in place; nothing leaves the board. */
  protected toggle(): void {
    this.folded.update((folded) => !folded);
  }
}
