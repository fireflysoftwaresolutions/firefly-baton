import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import {Tip, Tips} from './tooltip';

@Component({
  imports: [Tip],
  template: `
    <div style="width: 160px">
      <a class="row-link" href="#a" style="display: block">Git repository, default branch main and the review branches of the team</a>
      <span class="trunc" id="short" style="display: block">Pricing</span>
      <button id="copy" type="button" btTip="Copy the address" aria-label="Copy the address">C</button>
      <button id="more" type="button" popovertarget="more-menu" data-tip="More" aria-label="More for Fact check">…</button>
      <div id="more-menu" popover><button type="button">Give to…</button></div>
      <a class="row-link" id="clamped" href="#c" style="display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; white-space: normal">Cap EU fees in the fee engine for every country we serve, at the caps each regulator set this year</a>
      <a class="row-link" id="two-lines" href="#d" style="display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; white-space: normal">Cap EU fees in the fee engine</a>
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

  it('hides a control’s tip while the menu it opened is open, so the tip never covers the menu', async () => {
    const {tips, element} = await render();
    const more = element.querySelector('#more') as HTMLButtonElement;
    const menu = element.querySelector('#more-menu') as HTMLElement;
    over(more);
    expect(tips.current()).toBe('More');
    more.click();
    expect(menu.matches(':popover-open')).toBe(true);
    expect(tips.current()).toBeNull();
    // Back over its control while the menu is open: still no tip on the menu.
    over(more, menu);
    expect(tips.current()).toBeNull();
    menu.hidePopover();
    over(more);
    expect(tips.current()).toBe('More');
  });

  it('shows a name clamped to two lines whole, and nothing for one that ends within them (D853)', async () => {
    const {tips, element} = await render();
    over(element.querySelector('#clamped')!);
    expect(tips.current()).toBe('Cap EU fees in the fee engine for every country we serve, at the caps each regulator set this year');
    tips.hide();
    over(element.querySelector('#two-lines')!);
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
    await new Promise((resolve) => setTimeout(resolve));
    expect(tips.current()).toContain('review branches of the team');
    document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
    expect(tips.current()).toBeNull();
    expect(document.activeElement).toBe(link);
  });

  it('opens no tip of a cut part over an alert of the element that takes focus', async () => {
    const tips = TestBed.inject(Tips);
    tips.watch();
    const card = document.createElement('div');
    card.tabIndex = 0;
    card.innerHTML = '<p class="meta"><span class="trunc" style="display: block; width: 60px; overflow: hidden; white-space: nowrap">Research, EU fee benchmarks of the second quarter</span></p><p role="alert">It cannot go from Ready to Done.</p>';
    document.body.append(card);
    try {
      card.focus();
      await new Promise((resolve) => setTimeout(resolve));
      expect(tips.current()).toBeNull();
      card.querySelector('[role=alert]')!.remove();
      card.blur();
      card.focus();
      await new Promise((resolve) => setTimeout(resolve));
      expect(tips.current()).toBe('Research, EU fee benchmarks of the second quarter');
    } finally {
      card.remove();
    }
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

  it('names a control that takes focus as a menu opens, once the opening ends', async () => {
    // No host: its row link's overlay would cover the opener, and a person's click needs the opener uncovered.
    const tips = TestBed.inject(Tips);
    tips.watch();
    const opener = document.createElement('button');
    opener.textContent = 'Open';
    opener.setAttribute('popovertarget', 'tip-open-menu');
    const menu = document.createElement('div');
    menu.id = 'tip-open-menu';
    menu.setAttribute('popover', '');
    const item = document.createElement('button');
    item.setAttribute('autofocus', '');
    item.setAttribute('data-tip', 'Watch this item');
    item.setAttribute('aria-label', 'Watch this item');
    item.textContent = 'W';
    menu.append(item);
    document.body.append(opener, menu);
    const errors: unknown[] = [];
    const onError = (event: ErrorEvent) => errors.push(event.error);
    window.addEventListener('error', onError);
    try {
      // A person's click: the browser opens the menu and focuses its autofocus control inside its own show steps.
      await userEvent.click(opener);
      await new Promise((resolve) => setTimeout(resolve));
      expect(document.activeElement).toBe(item);
      expect(errors).toEqual([]);
      expect(tips.current()).toBe('Watch this item');
    } finally {
      window.removeEventListener('error', onError);
      menu.hidePopover();
      opener.remove();
      menu.remove();
    }
  });
});
