/** Whether an element starts its own box, so its text reads apart from its neighbors' (flex items, blocks). */
function standsApart(element: Element): boolean {
  const display = getComputedStyle(element).display;
  const parent = element.parentElement ? getComputedStyle(element.parentElement).display : 'block';
  return display !== 'inline' || parent.includes('flex') || parent.includes('grid');
}

function collect(element: Element, skip: (element: Element) => boolean): string {
  let text = '';
  const walk = (node: Node) => {
    if (node instanceof Element) {
      if (skip(node)) return;
      const apart = node !== element && standsApart(node);
      if (apart) text += ' ';
      node.childNodes.forEach(walk);
      if (apart) text += ' ';
      return;
    }
    if (node.nodeType === Node.TEXT_NODE) text += node.textContent ?? '';
  };
  walk(element);
  return text.replace(/\s+/g, ' ').replace(/\s+,/g, ',').trim();
}

/**
 * The text a screen reader reads from an element's contents: every text node outside aria-hidden subtrees, with
 * whitespace collapsed. For elements named by their contents (buttons, links, headings).
 */
export function spokenText(element: Element): string {
  return collect(element, (node) => node.getAttribute('aria-hidden') === 'true');
}

/** The text a sighted reader sees: every text node outside visually hidden (.vh) elements, whitespace collapsed. */
export function visibleText(element: Element | null): string {
  if (!element) return '';
  return collect(element, (node) => node.classList.contains('vh') || getComputedStyle(node).display === 'none');
}

/** Waits one task, for events the browser queues (a dialog's close, a resize observer). */
export function nextTask(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve));
}
