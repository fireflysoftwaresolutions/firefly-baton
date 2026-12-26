import {userEvent} from 'vitest/browser';

// The design system's buttons (system.css), which the test setup loads into every page. A button that works keeps
// focus with aria-disabled instead of disabled, so it must look disabled the same way, under the pointer too.

/** Waits until no transition runs on the element, so its style is the one its rules give it. */
async function settled(element: Element): Promise<void> {
  await Promise.all(element.getAnimations().map((animation) => animation.finished));
}

/** One busy button of each kind, and a toast's, in the theme given. */
function busyButtons(theme: string): HTMLButtonElement[] {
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
  return [...box.querySelectorAll('button')];
}

describe('Buttons', () => {
  afterEach(() => {
    document.querySelector('#buttons')?.remove();
    delete document.documentElement.dataset['theme'];
  });

  // Both themes: in the light one a plain button's hover color is its disabled color.
  it.each(['light', 'dark'])('keeps a busy button’s disabled look under the pointer, whatever its kind, in the %s theme', async (theme) => {
    const hovered: Record<string, string> = {};
    const resting: Record<string, string> = {};
    for (const [index, button] of busyButtons(theme).entries()) {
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

  // The working label says it; a turning icon would only draw the eye (DESIGN.md, Busy buttons).
  it('keeps a busy button’s own icon still', () => {
    const [button] = busyButtons('light');
    button.setAttribute('aria-busy', 'true');
    const icon = document.createElement('bt-icon');
    button.prepend(icon);
    expect([getComputedStyle(icon).animationName, icon.getAnimations().length]).toEqual(['none', 0]);
  });

  // A press held down on the button: what :active shows while the pointer stays pressed.
  it.each(['light', 'dark'])('keeps a busy button’s disabled look while it is pressed, whatever its kind, in the %s theme', async (theme) => {
    const pressed: Record<string, string> = {};
    const resting: Record<string, string> = {};
    for (const [index, button] of busyButtons(theme).entries()) {
      const name = `${index} ${button.className}`;
      await settled(button);
      resting[name] = getComputedStyle(button).backgroundColor;
      await userEvent.pointer({target: button, keys: '[MouseLeft>]'});
      expect(button.matches(':active'), `${name} is held down`).toBe(true);
      await settled(button);
      pressed[name] = getComputedStyle(button).backgroundColor;
      await userEvent.pointer({keys: '[/MouseLeft]'});
      await userEvent.unhover(button);
    }
    expect(pressed).toEqual(resting);
  });
});

/** Choose organization while one opens: the pressed row works (busy), the others wait (disabled), and one is free. */
function waitingRows(theme: string): Record<'busy' | 'waiting' | 'free', HTMLButtonElement> {
  document.documentElement.dataset['theme'] = theme;
  const box = document.createElement('div');
  box.id = 'rows';
  box.innerHTML = `
    <div class="row-list lined">
      <div class="row-item"><span class="cell"><button type="button" class="row-link busy" aria-disabled="true" aria-busy="true">Opening Acme…</button></span><span class="cell end"><bt-icon name="chevron-right"></bt-icon></span></div>
      <div class="row-item"><span class="cell"><button type="button" class="row-link waiting" disabled>Globex</button></span><span class="cell end"><bt-icon name="chevron-right"></bt-icon></span></div>
      <div class="row-item"><span class="cell"><button type="button" class="row-link free">Initech</button></span><span class="cell end"><bt-icon name="chevron-right"></bt-icon></span></div>
    </div>`;
  document.body.append(box);
  const link = (name: string) => box.querySelector<HTMLButtonElement>(`.row-link.${name}`)!;
  return {busy: link('busy'), waiting: link('waiting'), free: link('free')};
}

/** The color a token gives, as the browser computes it. */
function tokenColor(token: string): string {
  const probe = document.createElement('span');
  probe.style.color = `var(${token})`;
  document.body.append(probe);
  const color = getComputedStyle(probe).color;
  probe.remove();
  return color;
}

describe('Rows', () => {
  afterEach(() => {
    document.querySelector('#rows')?.remove();
    delete document.documentElement.dataset['theme'];
  });

  it.each(['light', 'dark'])('keeps a busy or waiting row’s look under the pointer, and lights a free one, in the %s theme', async (theme) => {
    const rows = waitingRows(theme);
    const lit: Record<string, boolean> = {};
    for (const [name, link] of Object.entries(rows)) {
      const row = link.closest('.row-item')!;
      await settled(row);
      const resting = getComputedStyle(row).backgroundColor;
      await userEvent.hover(link);
      await settled(row);
      lit[name] = getComputedStyle(row).backgroundColor !== resting;
      await userEvent.unhover(link);
    }
    expect(lit).toEqual({busy: false, waiting: false, free: true});
  });

  it.each(['light', 'dark'])('draws a waiting row in the disabled ink with the not-allowed cursor, and the busy one with the progress cursor, in the %s theme', (theme) => {
    const rows = waitingRows(theme);
    const look = (link: HTMLButtonElement) => [getComputedStyle(link).color, getComputedStyle(link).cursor];
    expect({busy: look(rows.busy)[1], waiting: look(rows.waiting), free: look(rows.free)}).toEqual({
      busy: 'progress',
      waiting: [tokenColor('--disabled-ink'), 'not-allowed'],
      free: [tokenColor('--text'), 'pointer'],
    });
  });

  it.each(['light', 'dark'])('draws a waiting row’s chevron in the disabled ink, and a free row’s in its own, in the %s theme', (theme) => {
    const rows = waitingRows(theme);
    // The chevron is an icon of its own, as on Choose organization: its color is the icon's, not its cell's.
    const chevron = (link: HTMLButtonElement) => getComputedStyle(link.closest('.row-item')!.querySelector('.cell.end bt-icon')!).color;
    expect({waiting: chevron(rows.waiting), free: chevron(rows.free)}).toEqual({waiting: tokenColor('--disabled-ink'), free: tokenColor('--muted')});
  });
});
