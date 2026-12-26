import {DOCUMENT} from '@angular/common';
import {DestroyRef, Directive, ElementRef, EnvironmentInjector, afterNextRender, inject} from '@angular/core';

/** A control a person changes: what the bar keeps focus for. */
type Control = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

function isControl(target: EventTarget | Element | null): target is Control {
  return target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target instanceof HTMLTextAreaElement;
}

/**
 * A save bar that keeps keyboard focus when it leaves. The bar shows while a page has unsaved changes and leaves on
 * Save or Discard, taking its focused button with it, so focus would fall to the page. When it leaves and focus is on
 * the page, focus moves to the first control the person changed while it showed, in the page's order, within the
 * region the bar sits in; a radio the change left unchecked hands focus to its group's checked choice.
 */
@Directive({selector: '[btSaveBar]'})
export class SaveBar {
  private readonly document = inject(DOCUMENT);
  private readonly bar = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  /** The region the bar sits in, read once: a removed bar has no parent. */
  private region: Element | null = null;
  private readonly changed = new Set<Control>();

  constructor() {
    const note = (event: Event) => {
      if (isControl(event.target) && this.within(event.target)) this.changed.add(event.target);
    };
    // The bar shows because of a change just made: the control that holds focus made it.
    queueMicrotask(() => {
      this.region = this.bar.parentElement;
      const active = this.document.activeElement;
      if (isControl(active) && this.within(active)) this.changed.add(active);
    });
    this.document.addEventListener('input', note, true);
    this.document.addEventListener('change', note, true);
    const injector = inject(EnvironmentInjector);
    inject(DestroyRef).onDestroy(() => {
      this.document.removeEventListener('input', note, true);
      this.document.removeEventListener('change', note, true);
      // After the render that removed the bar: the bar leaves before rows drawn by @for update, so only then does a
      // radio say whether Discard checked it again. A navigation has taken the controls by then.
      afterNextRender(
        () => {
          // Focus elsewhere, such as in a dialog or a field, stays where it is.
          const active = this.document.activeElement;
          if (active && active !== this.document.body) return;
          this.target()?.focus();
        },
        {injector},
      );
    });
  }

  private within(control: Control): boolean {
    const region = this.region ?? this.bar.parentElement;
    return !!region && region.contains(control) && !this.bar.contains(control);
  }

  /** The first changed control still in the page, in the page's order; for a radio, its group's checked choice. */
  private target(): Control | null {
    const [first] = [...this.changed]
      .filter((control) => control.isConnected && !control.disabled)
      .sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
    if (first instanceof HTMLInputElement && first.type === 'radio' && !first.checked && first.name) {
      const group = (first.form ?? this.region)?.querySelectorAll<HTMLInputElement>(`input[type="radio"][name="${CSS.escape(first.name)}"]`) ?? [];
      return [...group].find((radio) => radio.checked) ?? first;
    }
    return first ?? null;
  }
}
