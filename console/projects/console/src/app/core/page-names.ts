/** The name of the console page at a path, for "Sign in again to go back to Claims map." */
export function pageName(path: string): string {
  const clean = path.split(/[?#]/)[0];
  const rules: [RegExp, string][] = [
    [/^\/board/, 'the board'],
    [/^\/inbox/, 'your inbox'],
    [/^\/p\/[^/]+\/[^/]+\/claims/, 'Claims map'],
    [/^\/work/, 'My work'],
    [/^\/p\/[^/]+\/[^/]+\/items/, 'Work list'],
    [/^\/p\/[^/]+\/[^/]+\/work/, 'Work'],
    [/^\/p\/[^/]+\/[^/]+\/plans/, 'Plans'],
    [/^\/p\/[^/]+\/[^/]+\/policy/, 'Policy'],
    [/^\/p\/[^/]+\/[^/]+\/lessons/, 'Lessons to confirm'],
    [/^\/p\/[^/]+\/[^/]+/, 'the project overview'],
    [/^\/items\//, 'the work item'],
    [/^\/plans\//, 'the plan'],
    [/^\/trace/, 'Trace'],
    [/^\/members/, 'Members'],
    [/^\/devices/, 'Devices and connectors'],
    [/^\/data-requests/, 'Data requests'],
    [/^\/definitions/, 'Types and playbooks'],
    [/^\/device/, 'the device sign-in'],
  ];
  return rules.find(([rule]) => rule.test(clean))?.[1] ?? 'the board';
}
