import {Component, ElementRef, computed, input, output, signal, viewChild} from '@angular/core';
import {BusyButton, FailureLine, Icon, type Said} from 'baton-ui';
import {activeMention, insertMention, memberHandle} from '../pages/item/mentions';

export interface MentionCandidate {
  readonly name: string;
  readonly kind: 'member' | 'team';
  /** What the reader sees under the name: "Payments team", "Member". */
  readonly detail: string;
}

const LIMIT = 8;

/**
 * A comment field that suggests members and teams after `@` (the combobox pattern on a text area): the text area
 * keeps focus, Up and Down move through the listbox of suggestions, Enter or Tab inserts the handle, Esc closes it.
 * The draft stays when sending fails.
 */
@Component({
  selector: 'bt-mention-composer',
  imports: [BusyButton, FailureLine, Icon],
  template: `
    <form class="composer" (submit)="submit($event)">
      <label class="field" [for]="id">
        {{ label() }}
        <span class="hint" [id]="id + '-hint'">Use &#64; to mention someone; they get it in their inbox.</span>
      </label>
      <div class="wrap">
        <textarea
          #field
          [id]="id"
          [value]="draft()"
          [attr.maxlength]="10000"
          [attr.aria-describedby]="id + '-hint ' + id + '-status'"
          [attr.aria-activedescendant]="open() && active() >= 0 ? id + '-option-' + active() : null"
          [attr.aria-invalid]="error() ? true : null"
          [placeholder]="placeholder()"
          (input)="onInput()"
          (keydown)="onKeydown($event)"
          (blur)="closeSoon()"
          (click)="onInput()"
        ></textarea>
        @if (open()) {
          <ul class="suggestions" role="listbox" [id]="id + '-listbox'" [attr.aria-label]="'People and teams to mention'">
            @for (candidate of shown(); track candidate.kind + candidate.name; let i = $index) {
              <!-- Options take no focus: the text area keeps it and points at the active option (aria-activedescendant), and its keydown handles the keys. -->
              <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
              <li
                role="option"
                [id]="id + '-option-' + i"
                [attr.aria-selected]="i === active()"
                (mousedown)="$event.preventDefault()"
                (click)="choose(candidate)"
              >
                <bt-icon [name]="candidate.kind === 'team' ? 'users' : 'user'" />
                <span class="name"><bdi>{{ candidate.name }}</bdi></span>
                <span class="detail">{{ candidate.detail }}</span>
              </li>
            }
          </ul>
        }
      </div>
      <p class="vh" [id]="id + '-status'" role="status">{{ status() }}</p>
      @if (error(); as error) {
        <div class="error-line"><bt-icon name="circle-x" /><bt-failure-line quiet [said]="error" /></div>
      }
      <div class="actions">
        <button type="submit" class="btn primary" [btBusy]="busy()">{{ busy() ? busyLabel() : actionLabel() }}</button>
      </div>
    </form>
  `,
  styleUrl: './mention-composer.css',
})
export class MentionComposer {
  private static next = 0;
  readonly candidates = input<readonly MentionCandidate[]>([]);
  readonly label = input('Comment');
  readonly placeholder = input('Comment… (use @ to mention someone)');
  readonly actionLabel = input('Comment');
  readonly busyLabel = input('Posting…');
  readonly busy = input(false);
  /** The refusal of the last send, shown in place; the draft is kept. */
  /** Why the last send failed: a plain sentence, or one with baton's failure behind it for Copy details. */
  readonly error = input<string | Said | null>(null);
  readonly send = output<string>();

  protected readonly id = `bt-composer-${MentionComposer.next++}`;
  protected readonly draft = signal('');
  private readonly query = signal<{start: number; query: string} | null>(null);
  protected readonly active = signal(0);
  private readonly field = viewChild.required<ElementRef<HTMLTextAreaElement>>('field');
  private closeTimer: ReturnType<typeof setTimeout> | null = null;

  protected readonly shown = computed(() => {
    const query = this.query();
    if (!query) return [];
    const typed = memberHandle(query.query);
    // A name matches when it, or one of its words, starts with what was typed: "an" finds Ana Ruiz, "ok" Ben Okafor.
    return this.candidates()
      .filter((candidate) => {
        const handle = memberHandle(candidate.name);
        return !typed || handle.startsWith(typed) || handle.split('-').some((word) => word.startsWith(typed));
      })
      .slice(0, LIMIT);
  });
  protected readonly open = computed(() => this.query() !== null && this.shown().length > 0);
  protected readonly status = computed(() => {
    if (!this.query()) return '';
    const count = this.shown().length;
    if (!count) return 'No one to mention matches.';
    return `${count} ${count === 1 ? 'suggestion' : 'suggestions'}. Up and Down to choose, Enter to insert.`;
  });

  /** Sets the text, for an edit of an existing comment. */
  setDraft(text: string): void {
    this.draft.set(text);
  }

  /** Empties the field after a send that went through. */
  clear(): void {
    this.draft.set('');
    this.query.set(null);
  }

  focus(): void {
    this.field().nativeElement.focus();
  }

  protected onInput(): void {
    const field = this.field().nativeElement;
    this.draft.set(field.value);
    this.query.set(activeMention(field.value, field.selectionStart ?? field.value.length));
    this.active.set(0);
  }

  protected onKeydown(event: KeyboardEvent): void {
    if (!this.open() || event.isComposing) return;
    const total = this.shown().length;
    switch (event.key) {
      case 'ArrowDown':
        this.active.set((this.active() + 1) % total);
        break;
      case 'ArrowUp':
        this.active.set((this.active() - 1 + total) % total);
        break;
      case 'Enter':
      case 'Tab':
        this.choose(this.shown()[this.active()]);
        break;
      case 'Escape':
        this.query.set(null);
        event.stopPropagation();
        break;
      default:
        return;
    }
    event.preventDefault();
  }

  protected choose(candidate: MentionCandidate | undefined): void {
    const query = this.query();
    if (!candidate || !query) return;
    const next = insertMention(this.draft(), query, memberHandle(candidate.name));
    this.draft.set(next.text);
    this.query.set(null);
    const field = this.field().nativeElement;
    field.value = next.text;
    field.focus();
    field.setSelectionRange(next.caret, next.caret);
  }

  protected closeSoon(): void {
    if (this.closeTimer) clearTimeout(this.closeTimer);
    this.closeTimer = setTimeout(() => this.query.set(null), 150);
  }

  protected submit(event: Event): void {
    event.preventDefault();
    const text = this.draft().trim();
    if (!text || this.busy()) return;
    this.send.emit(text);
  }
}
