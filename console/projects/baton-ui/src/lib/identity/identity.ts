import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';
import {Icon} from '../icon/icon';
import {listOf} from '../text/words';

export type PersonStatus = 'active' | 'idle' | 'stale';
export type SessionState = PersonStatus | 'ended';

/** "Ana Ruiz" → "AR", "Lea van der Park" → "LP", "ana@old-mac" → "AN": what a person's or team's circle shows. */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length >= 2) return (words[0][0] + words[words.length - 1][0]).toUpperCase();
  const letters = (words[0] ?? '').replace(/[^\p{L}\p{N}]/gu, '');
  return letters.slice(0, 2).toUpperCase();
}

const STATUS_WORDS: Record<PersonStatus, string> = {active: 'active', idle: 'idle', stale: 'stale'};

/**
 * A person: a circle with initials (32 px in headers, 24 px in rows) and at most one status mark: a filled dot when
 * active, a ring when idle, a dashed ring when stale, nothing without a live session. Decorative by default, because
 * the person's name is written next to it; otherwise an image named with the status.
 */
@Component({
  selector: 'bt-avatar',
  template: `{{ letters() }}`,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class: 'avatar',
    '[class.sm]': "size() === 'sm'",
    '[attr.data-status]': 'status()',
    '[attr.role]': "decorative() ? null : 'img'",
    '[attr.aria-label]': 'decorative() ? null : spoken()',
    '[attr.aria-hidden]': "decorative() ? 'true' : null",
  },
})
export class Avatar {
  readonly name = input.required<string>();
  readonly status = input<PersonStatus | null>(null);
  readonly size = input<'md' | 'sm'>('md');
  readonly decorative = input(true);
  protected readonly letters = computed(() => initials(this.name()));
  protected readonly spoken = computed(() => {
    const status = this.status();
    return `${this.name()}, ${status ? STATUS_WORDS[status] : 'no live session'}`;
  });
}

/**
 * An agent: the circle of the person it works for with a square agent badge, so the mark always names the person.
 * Its name for screen readers is "Codex, working for Ben Okafor".
 */
@Component({
  selector: 'bt-agent-mark',
  imports: [Icon],
  template: `<span class="avatar" [class.sm]="size() === 'sm'" aria-hidden="true">{{ letters() }}</span><bt-icon class="badge" name="bot" [size]="10" />`,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class: 'agent-mark',
    '[class.lg]': "size() === 'md'",
    '[attr.role]': "decorative() ? null : 'img'",
    '[attr.aria-label]': 'decorative() ? null : spoken()',
    '[attr.aria-hidden]': "decorative() ? 'true' : null",
  },
})
export class AgentMark {
  readonly person = input.required<string>();
  readonly agent = input.required<string>();
  readonly size = input<'md' | 'sm'>('sm');
  readonly decorative = input(true);
  protected readonly letters = computed(() => initials(this.person()));
  protected readonly spoken = computed(() => `${this.agent()}, working for ${this.person()}`);
}

/** A team: a rounded square with its initials. */
@Component({
  selector: 'bt-team-mark',
  template: `{{ letters() }}`,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class: 'team-mark',
    '[class.lg]': "size() === 'md'",
    '[attr.role]': "decorative() ? null : 'img'",
    '[attr.aria-label]': 'decorative() ? null : name()',
    '[attr.aria-hidden]': "decorative() ? 'true' : null",
  },
})
export class TeamMark {
  readonly name = input.required<string>();
  readonly size = input<'md' | 'sm'>('sm');
  readonly decorative = input(true);
  protected readonly letters = computed(() => initials(this.name()));
}

const STACK_MAX = 4;

/** A stack of who holds something: 24 px circles overlapping by 4 px, at most four, then "+3"; named in full. */
@Component({
  selector: 'bt-marks',
  template: `
    @for (name of shown(); track $index) {
      <span class="avatar sm" aria-hidden="true">{{ letters(name) }}</span>
    }
    @if (rest() > 0) {
      <span class="avatar sm" aria-hidden="true">+{{ rest() }}</span>
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {class: 'marks', role: 'img', '[attr.aria-label]': 'spoken()'},
})
export class Marks {
  readonly names = input.required<readonly string[]>();
  protected readonly shown = computed(() => this.names().slice(0, STACK_MAX));
  protected readonly rest = computed(() => Math.max(0, this.names().length - STACK_MAX));
  protected readonly spoken = computed(() => listOf(this.names()));
  protected letters(name: string): string {
    return initials(name);
  }
}

const SESSION_WORDS: Record<SessionState, string> = {active: 'Active', idle: 'Idle', stale: 'Stale', ended: 'Ended'};

/** A session's state by its shape, never by color alone: a filled dot, a ring, a dashed ring, a dotted ring. */
@Component({
  selector: 'bt-session-mark',
  template: ``,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class: 'mark',
    '[class]': 'state()',
    role: 'img',
    '[attr.aria-label]': 'spoken()',
  },
})
export class SessionMark {
  readonly state = input.required<SessionState>();
  protected readonly spoken = computed(() => SESSION_WORDS[this.state()]);
}
