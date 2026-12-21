import {Component, computed, inject, input, signal} from '@angular/core';
import {Icon} from '../icon/icon';
import {LiveAnnouncer} from '../live/live-announcer';

/**
 * A command to run where the console cannot act in v1: monospace, with a Copy button. After copying the button
 * reads "Copied" for 2 seconds and screen readers hear "Copied. Run it in your terminal."
 */
@Component({
  selector: 'bt-command',
  imports: [Icon],
  template: `
    <div class="cmd">
      <code>@for (word of words(); track $index) {@if ($index) {&ngsp;}<span class="word">{{ word }}</span>}</code>
      <button type="button" class="btn quiet small" (click)="copy()" [attr.aria-label]="copied() ? 'Copied' : 'Copy the command ' + command()">
        <bt-icon [name]="copied() ? 'check' : 'copy'" />
        <span aria-hidden="true">{{ copied() ? 'Copied' : 'Copy' }}</span>
      </button>
    </div>
  `,
  styles: `
    .cmd {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      background: var(--canvas);
      padding: var(--space-1) var(--space-1) var(--space-1) var(--space-3);
      max-width: 100%;
    }
    code {
      flex: 1;
      font-size: 13px;
      min-width: 0;
    }
    /* The command breaks between words only, never inside an id such as T-ihu5cyodam75. */
    .word {
      white-space: nowrap;
    }
  `,
})
export class Command {
  readonly command = input.required<string>();
  protected readonly words = computed(() => this.command().split(' '));
  protected readonly copied = signal(false);
  private readonly announcer = inject(LiveAnnouncer);
  private timer: ReturnType<typeof setTimeout> | null = null;

  async copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(this.command());
    } catch {
      this.announcer.announce('Copying did not work here. Select the command and copy it.');
      return;
    }
    this.copied.set(true);
    this.announcer.announce('Copied. Run it in your terminal.');
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => this.copied.set(false), 2000);
  }
}
