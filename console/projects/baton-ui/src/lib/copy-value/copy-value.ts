import {Component, inject, input, signal} from '@angular/core';
import {Icon} from '../icon/icon';
import {LiveAnnouncer} from '../live/live-announcer';

/**
 * A value the reader pastes somewhere else (a redirect address, a DNS record): monospace, cut nowhere, with a Copy
 * button named by what it copies. After copying the button reads "Copied" for 2 seconds and screen readers hear
 * "Copied the redirect address."
 */
@Component({
  selector: 'bt-copy-value',
  imports: [Icon],
  template: `
    <div class="cmd">
      <code>{{ value() }}</code>
      <button type="button" class="btn quiet" (click)="copy()" [attr.aria-label]="copied() ? 'Copied' : 'Copy ' + what()">
        <bt-icon [name]="copied() ? 'check' : 'copy'" />
        <span aria-hidden="true">{{ copied() ? 'Copied' : 'Copy' }}</span>
      </button>
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
  `,
})
export class CopyValue {
  readonly value = input.required<string>();
  /** What the value is, for the button's name and the announcement: "the redirect address". */
  readonly what = input.required<string>();
  protected readonly copied = signal(false);
  private readonly announcer = inject(LiveAnnouncer);
  private timer: ReturnType<typeof setTimeout> | null = null;

  async copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(this.value());
    } catch {
      this.announcer.announce(`Copying did not work here. Select ${this.what()} and copy it.`);
      return;
    }
    this.copied.set(true);
    this.announcer.announce(`Copied ${this.what()}.`);
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => this.copied.set(false), 2000);
  }
}
