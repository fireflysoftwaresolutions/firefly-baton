import {Component, computed, input} from '@angular/core';
import {Icon, type Comment} from 'baton-ui';
import {splitMentions} from '../pages/item/mentions';

/**
 * A comment's text with its mentions as names and the mention icon, never as markup (R25.4): text nodes only,
 * `dir="auto"`, line breaks kept, links not made clickable.
 */
@Component({
  selector: 'bt-mention-text',
  imports: [Icon],
  template: `
    <p class="text" dir="auto">@for (part of parts(); track $index) {@if (part.kind === 'mention') {<span class="mention"><bt-icon name="at-sign" [size]="14" /><bdi>{{ part.name }}</bdi></span>} @else {<ng-container>{{ part.text }}</ng-container>}}</p>
  `,
  styles: `
    .text {
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      font: var(--type-body);
    }
    .mention {
      display: inline-flex;
      align-items: center;
      gap: 1px;
      font-weight: 600;
      color: var(--text);
      vertical-align: bottom;
    }
  `,
})
export class MentionText {
  readonly text = input.required<string>();
  readonly mentions = input<Comment['mentions']>([]);
  protected readonly parts = computed(() => splitMentions(this.text(), this.mentions()));
}
