import {userEvent} from 'vitest/browser';

/**
 * Presses Escape again and again, as a person who wants out of a dialog while baton works, and answers whether the
 * dialog is still open. Chromium lets a page cancel a modal dialog's close request only while the page has user
 * activation to spend, and each canceled Escape spends it; how much a page has depends on what happened on it before.
 * So the helper presses at least twice, and on until an Escape brings no close request the page could cancel: a dialog
 * that holds itself open by canceling Escape has closed by then, and one that ignores close requests is still open.
 */
export async function openAfterEscapes(dialog: HTMLDialogElement): Promise<boolean> {
  for (let press = 1; press <= 50; press++) {
    let cancelable = false;
    const watch = (event: Event) => (cancelable = event.cancelable);
    dialog.addEventListener('cancel', watch);
    await userEvent.keyboard('{Escape}');
    dialog.removeEventListener('cancel', watch);
    if (!dialog.open || (press >= 2 && !cancelable)) break;
  }
  return dialog.open;
}
