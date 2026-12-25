import {userEvent} from 'vitest/browser';

// The design system's buttons (system.css), which the test setup loads into every page. A button that works keeps
// focus with aria-disabled instead of disabled, so it must look disabled the same way, under the pointer too.

/** Waits until no transition runs on the element, so its style is the one its rules give it. */
async function settled(element: Element): Promise<void> {
  await Promise.all(element.getAnimations().map((animation) => animation.finished));
}

describe('Buttons', () => {
  afterEach(() => {
    document.querySelector('#buttons')?.remove();
    delete document.documentElement.dataset['theme'];
  });

  // Both themes: in the light one a plain button's hover color is its disabled color.
  it.each(['light', 'dark'])('keeps a busy button’s disabled look under the pointer, whatever its kind, in the %s theme', async (theme) => {
    document.documentElement.dataset['theme'] = theme;
    const box = document.createElement('div');
    box.id = 'buttons';
    box.innerHTML = `
      <button type="button" class="btn" aria-disabled="true">Confirming…</button>
      <button type="button" class="btn primary" aria-disabled="true">Saving…</button>
      <button type="button" class="btn danger" aria-disabled="true">Working…</button>
      <button type="button" class="btn quiet" aria-disabled="true">Working…</button>
      <div class="toast"><button type="button" class="btn" aria-disabled="true">Undoing…</button></div>`;
    document.body.append(box);
    const hovered: Record<string, string> = {};
    const resting: Record<string, string> = {};
    for (const [index, button] of [...box.querySelectorAll('button')].entries()) {
      const name = `${index} ${button.className}`;
      await settled(button);
      resting[name] = getComputedStyle(button).backgroundColor;
      await userEvent.hover(button);
      await settled(button);
      hovered[name] = getComputedStyle(button).backgroundColor;
      await userEvent.unhover(button);
    }
    expect(hovered).toEqual(resting);
  });
});
