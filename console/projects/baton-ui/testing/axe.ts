import axe from 'axe-core';

/**
 * Runs axe-core on a rendered element in the test browser and fails with a readable list of violations.
 * Rules that need a whole page (landmarks, a page heading, the document title) are left to the end-to-end checks.
 */
export async function expectNoAxeViolations(element: Element, options: {skip?: readonly string[]} = {}): Promise<void> {
  // A transition still running, such as a reveal link fading in under a pointer an earlier test left over the page,
  // is measured mid-way and fails color contrast at random: check the element as it settles. Endless animations (a
  // busy skeleton's breathing, a spinner) and paused ones never finish, so only running, finite ones are waited for.
  const settling = element
    .getAnimations({subtree: true})
    .filter(
      (animation) =>
        animation.playState === 'running' && animation.effect?.getComputedTiming().iterations !== Infinity,
    );
  await Promise.all(settling.map((animation) => animation.finished.catch(() => undefined)));
  const skipped = Object.fromEntries((options.skip ?? []).map((rule) => [rule, {enabled: false}]));
  const results = await axe.run(element, {
    resultTypes: ['violations'],
    rules: {
      ...skipped,
      region: {enabled: false},
      'page-has-heading-one': {enabled: false},
      'landmark-one-main': {enabled: false},
      'document-title': {enabled: false},
      'html-has-lang': {enabled: false},
    },
  });
  const lines = results.violations.flatMap((violation) =>
    violation.nodes.map((node) => `${violation.id}: ${violation.help} at ${node.target.join(' ')}`),
  );
  expect(lines).toEqual([]);
}
