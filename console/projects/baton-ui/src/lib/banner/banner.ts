import {Component, computed, input} from '@angular/core';
import {Icon} from '../icon/icon';
import type {IconName} from '../../brand/icons';

type Tone = 'danger' | 'warning' | 'info' | 'success';

const TONE_ICONS: Record<Tone, IconName> = {
  danger: 'circle-x',
  warning: 'triangle-alert',
  info: 'info',
  success: 'badge-check',
};

/**
 * A message in place of content or above it: what happened, what still works, what to do. Danger for errors,
 * warning for read-only, stale and offline states, info for neutral notes. Actions go in the `actions` slot.
 */
@Component({
  selector: 'bt-banner',
  imports: [Icon],
  template: `
    <div class="banner" [attr.data-tone]="tone()" [attr.role]="role()">
      <bt-icon [name]="icon() ?? toneIcon()" [size]="20" />
      <div class="grow">
        @if (heading(); as heading) {
          <p class="heading">{{ heading }}</p>
        }
        <div class="body"><ng-content /></div>
      </div>
      <div class="banner-actions"><ng-content select="[actions]" /></div>
    </div>
  `,
  styles: `
    :host {
      display: block;
    }
    .banner {
      display: flex;
      gap: var(--space-3);
      align-items: flex-start;
      padding: var(--space-3) var(--space-4);
      border-radius: var(--radius-md);
      border: 1px solid;
    }
    .grow {
      flex: 1;
      display: grid;
      gap: 4px;
      min-width: 0;
    }
    .heading {
      font-weight: 600;
    }
    [data-tone='danger'] {
      color: var(--danger-ink);
      background: var(--danger-bg);
      border-color: var(--claim-conflict-edge);
    }
    [data-tone='warning'] {
      color: var(--warning-ink);
      background: var(--warning-bg);
      border-color: var(--session-stale-edge);
    }
    [data-tone='info'] {
      color: var(--info-ink);
      background: var(--info-bg);
      border-color: var(--claim-shared-edge);
    }
    [data-tone='success'] {
      color: var(--success-ink);
      background: var(--success-bg);
      border-color: var(--result-passed-edge);
    }
    .banner-actions:empty {
      display: none;
    }
    .banner-actions {
      display: flex;
      gap: var(--space-2);
      flex-wrap: wrap;
    }
    @media (max-width: 759.98px) {
      .banner {
        flex-wrap: wrap;
      }
      .banner-actions {
        flex-basis: 100%;
      }
    }
  `,
})
export class Banner {
  readonly tone = input<Tone>('info');
  readonly heading = input<string | undefined>(undefined);
  readonly icon = input<IconName | undefined>(undefined);
  /** `alert` for the result of the reader's own action; `status` for states the page shows; `none` to stay quiet. */
  readonly live = input<'alert' | 'status' | 'none'>('status');
  protected readonly toneIcon = computed(() => TONE_ICONS[this.tone()]);
  protected readonly role = computed(() => (this.live() === 'none' ? null : this.live()));
}
