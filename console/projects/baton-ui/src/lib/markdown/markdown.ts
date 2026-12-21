import {Component, computed, input} from '@angular/core';
import {NgTemplateOutlet} from '@angular/common';
import {Icon} from '../icon/icon';
import {MdBlock, parseMarkdown} from './markdown-ast';

/**
 * A plan or document body: Markdown rendered as Angular text nodes from a safe subset (no raw HTML, no scripts,
 * only http: and https: links, each showing its target). Prose keeps the 576 px reading measure; tables and
 * code may run wider and scroll in their own box (review C22). Requirement and criterion ids get an anchor and
 * a "Trace" link when `traceHref` is given.
 */
@Component({
  selector: 'bt-markdown',
  imports: [NgTemplateOutlet, Icon],
  templateUrl: './markdown.html',
  styleUrl: './markdown.css',
})
export class Markdown {
  readonly source = input.required<string>();
  readonly topLevel = input(2);
  /** The console URL that traces a requirement of this document, or null for documents without (kind doc). */
  readonly traceHref = input<((anchor: string) => string) | null>(null);
  protected readonly blocks = computed<MdBlock[]>(() => parseMarkdown(this.source(), this.topLevel()));
}
