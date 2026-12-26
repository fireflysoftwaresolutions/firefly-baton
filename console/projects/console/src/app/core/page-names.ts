import {projectPathOf} from './routes';

/** A project's pages by the module path after its key (`live/in-use`), for "Sign in again to go back to In use." */
const PROJECT_PAGES: Record<string, string> = {
  '': 'the project overview',
  work: 'Work',
  'work/list': 'Work',
  'work/plans': 'Plans',
  'work/milestones': 'Milestones',
  live: 'Live',
  'live/in-use': 'In use',
  history: 'History',
  'history/standup': 'Standup',
  settings: 'Project settings',
  'settings/members': 'Project settings',
  'settings/sources': 'Project settings',
  'settings/claim-rules': 'Project settings',
  'settings/lessons': 'Project settings',
};

/** The name of the console page at a path, for "Sign in again to go back to Live." */
export function pageName(path: string): string {
  const clean = path.split(/[?#]/)[0];
  const project = projectPathOf(clean);
  if (project) return PROJECT_PAGES[project.rest.join('/')] ?? 'the project overview';
  const rules: [RegExp, string][] = [
    [/^\/inbox/, 'your inbox'],
    [/^\/my-work/, 'My work'],
    [/^\/my-agents/, 'My agents'],
    [/^\/my-data/, 'Your data'],
    [/^\/live\/in-use/, 'In use'],
    [/^\/live/, 'Live'],
    [/^\/history\/standup/, 'Standup'],
    [/^\/history/, 'History'],
    [/^\/items\//, 'the work item'],
    [/^\/plans\//, 'the plan'],
    [/^\/confirm\//, 'the request to confirm'],
    [/^\/org\/people/, 'People'],
    [/^\/org\/teams/, 'Teams'],
    [/^\/org\/devices/, 'Agents and devices'],
    [/^\/org\/work-types/, 'Work types'],
    [/^\/org\/data-requests/, 'Data requests'],
    [/^\/org\/sign-in/, 'Sign-in'],
    [/^\/device/, 'the device sign-in'],
  ];
  return rules.find(([rule]) => rule.test(clean))?.[1] ?? 'your inbox';
}
