import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Tip, Tips} from './tooltip';

@Component({
  imports: [Tip],
  template: `
    <div style="width: 160px">
      <a class="row-link" href="#a" style="display: block">Git repository, default branch main and the review branches of the team</a>
      <span class="trunc" id="short" style="display: block">Pricing</span>
      <button id="copy" type="button" btTip="Copy the address" aria-label="Copy the address">C</button>
    </div>
  `,
})
class Host {}

function over(element: Element, from: Element | null = null): void {
  element.dispatchEvent(new PointerEvent('pointerover', {bubbles: true, relatedTarget: from}));
}

function out(element: Element, to: Element | null): void {
  element.dispatchEvent(new PointerEvent('pointerout', {bubbles: true, relatedTarget: to}));
}

async function render() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const tips = TestBed.inject(Tips);
  tips.watch();
  const element = fixture.nativeElement as HTMLElement;
  return {fixture, tips, element, link: element.querySelector('.row-link') as HTMLElement};
}

describe('Tips', () => {
  afterEach(() => TestBed.inject(Tips).hide());

  it('shows a cut value whole on hover, and closes when the pointer leaves', async () => {
    const {tips, link} = await render();
    over(link);
    expect(tips.current()).toBe('Git repository, default branch main and the review branches of the team');
    out(link, document.body);
    expect(tips.current()).toBeNull();
  });

  it('shows nothing for a value that fits', async () => {
    const {tips, element} = await render();
    over(element.querySelector('#short')!);
    expect(tips.current()).toBeNull();
  });

  it('shows the cut value on keyboard focus too, and Escape dismisses it without moving focus', async () => {
    const {tips, link} = await render();
    link.focus();
    await Promise.resolve();
    expect(tips.current()).toContain('review branches of the team');
    document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
    expect(tips.current()).toBeNull();
    expect(document.activeElement).toBe(link);
  });

  it('stays open while the pointer moves onto the tip (hoverable)', async () => {
    const {tips, link} = await render();
    over(link);
    const tip = document.querySelector('.tip') as HTMLElement;
    out(link, tip);
    expect(tips.current()).not.toBeNull();
    tip.dispatchEvent(new PointerEvent('pointerleave', {relatedTarget: document.body}));
    expect(tips.current()).toBeNull();
  });

  it('names an icon-only control, sits below it, and stays hidden from screen readers', async () => {
    const {tips, element} = await render();
    const copy = element.querySelector('#copy') as HTMLElement;
    over(copy);
    expect(tips.current()).toBe('Copy the address');
    const tip = document.querySelector('.tip') as HTMLElement;
    expect(tip.getAttribute('aria-hidden')).toBe('true');
    expect(tip.getBoundingClientRect().top).toBeGreaterThanOrEqual(copy.getBoundingClientRect().bottom);
  });

  it('names the opener again when a menu it opened closes, without breaking the menu', async () => {
    const {tips} = await render();
    const opener = document.createElement('button');
    opener.setAttribute('data-tip', 'More');
    opener.setAttribute('popovertarget', 'tip-menu');
    const menu = document.createElement('div');
    menu.id = 'tip-menu';
    menu.setAttribute('popover', '');
    const item = document.createElement('button');
    item.textContent = 'Reassign…';
    menu.append(item);
    document.body.append(opener, menu);
    const errors: unknown[] = [];
    const onError = (event: ErrorEvent) => errors.push(event.error);
    window.addEventListener('error', onError);
    try {
      opener.focus();
      opener.click();
      item.focus();
      // Closing the menu gives focus back to its opener in the middle of the hide: the tip must wait for it to end.
      menu.hidePopover();
      await new Promise((resolve) => setTimeout(resolve));
      expect(errors).toEqual([]);
      expect(tips.current()).toBe('More');
    } finally {
      window.removeEventListener('error', onError);
      opener.remove();
      menu.remove();
    }
  });
});
