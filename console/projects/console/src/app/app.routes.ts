import {inject} from '@angular/core';
import {CanActivateFn, Router, Routes} from '@angular/router';
import {ConsoleSession} from './core/session';
import {withIcons} from './core/icons';
import {inboxMatcher, projectMatcher} from './core/routes';
import {Shell} from './shell/shell';

/** The console needs a signed-in reader: otherwise sign-in, then back to the same page. */
export const signedIn: CanActivateFn = async (_route, state) => {
  const session = inject(ConsoleSession);
  const router = inject(Router);
  try {
    await session.ensureMeta();
    const me = await session.load();
    if (me) return true;
    return router.createUrlTree(['/sign-in'], {queryParams: {return_to: state.url}});
  } catch {
    return router.createUrlTree(['/sign-in'], {queryParams: {return_to: state.url}});
  }
};

// Each page loads with the icon table, which is not in the first bundle (core/icons.ts).
export const routes: Routes = withIcons([
  {path: 'sign-in', title: 'Sign in · baton', loadComponent: () => import('./sign-in/sign-in').then((m) => m.SignIn)},
  {path: 'choose-organization', title: 'Choose an organization · baton', loadComponent: () => import('./sign-in/choose-organization').then((m) => m.ChooseOrganization)},
  {path: 'step-up-done', title: 'Signed in again · baton', loadComponent: () => import('./pages/step-up-done/step-up-done').then((m) => m.StepUpDone)},
  // Where a test sign-in's window lands (D346): it tells the Sign-in page's tab, then closes.
  {path: 'org/sign-in/tested', title: 'Test sign-in · baton', loadComponent: () => import('./pages/sign-in-settings/tested').then((m) => m.TestedPage)},
  // A link an admin sent to move a member's sign-in to the organization's provider (R61.9): a gate of its own, which
  // signs in the old way when needed.
  {path: 'link/:id', title: 'Move your sign-in · baton', loadComponent: () => import('./pages/link/link').then((m) => m.LinkPage)},
  // A gate like sign-in, behind sign-in: the code to compare and nothing of the console around it to click away to.
  {path: 'device', title: 'Sign in a device · baton', canActivate: [signedIn], loadComponent: () => import('./pages/device/device').then((m) => m.DevicePage)},
  {
    path: '',
    component: Shell,
    canActivate: [signedIn],
    children: [
      // The console's home is the Inbox (D248). Old addresses go without redirects (D267).
      {path: '', pathMatch: 'full', redirectTo: 'inbox'},
      // You: what waits for you, what you are responsible for, the agents that act for you, your data.
      {matcher: inboxMatcher, title: 'Inbox · baton', loadComponent: () => import('./pages/inbox/inbox').then((m) => m.InboxPage)},
      {path: 'my-work', title: 'My work · baton', loadComponent: () => import('./pages/my-work/my-work').then((m) => m.MyWorkPage)},
      {path: 'my-agents', title: 'My agents · baton', data: {scope: 'mine'}, loadComponent: () => import('./pages/devices/devices').then((m) => m.DevicesPage)},
      {path: 'my-data', title: 'Your data · baton', data: {scope: 'mine'}, loadComponent: () => import('./pages/data-requests/data-requests').then((m) => m.DataRequestsPage)},
      // A project's five modules: Overview, Work, Live, History and Project settings.
      {matcher: projectMatcher([]), title: 'Overview · baton', loadComponent: () => import('./pages/project/overview').then((m) => m.ProjectOverviewPage)},
      {matcher: projectMatcher(['work']), title: 'Work · baton', loadComponent: () => import('./pages/work/work').then((m) => m.WorkPage)},
      {matcher: projectMatcher(['work', 'list']), title: 'Work · baton', loadComponent: () => import('./pages/items/items').then((m) => m.ItemsPage)},
      {matcher: projectMatcher(['work', 'plans']), title: 'Plans · baton', loadComponent: () => import('./pages/plans/plans').then((m) => m.PlansPage)},
      {matcher: projectMatcher(['work', 'milestones']), title: 'Milestones · baton', loadComponent: () => import('./pages/project/milestones').then((m) => m.ProjectMilestonesPage)},
      {matcher: projectMatcher(['live']), title: 'Live · baton', loadComponent: () => import('./pages/live/live').then((m) => m.LivePage)},
      {matcher: projectMatcher(['live', 'in-use']), title: 'In use · baton', loadComponent: () => import('./pages/in-use/in-use').then((m) => m.InUsePage)},
      {matcher: projectMatcher(['history']), title: 'History · baton', loadComponent: () => import('./pages/history/history').then((m) => m.HistoryPage)},
      {matcher: projectMatcher(['settings']), title: 'Project settings · baton', loadComponent: () => import('./pages/project/settings').then((m) => m.ProjectSettingsPage)},
      {matcher: projectMatcher(['settings', 'members']), title: 'Project settings · baton', loadComponent: () => import('./pages/project/members').then((m) => m.ProjectMembersPage)},
      {matcher: projectMatcher(['settings', 'sources']), title: 'Project settings · baton', loadComponent: () => import('./pages/project/sources').then((m) => m.ProjectSourcesPage)},
      {
        matcher: projectMatcher(['settings', 'claim-rules']),
        title: 'Project settings · baton',
        loadComponent: () => import('./pages/policy/policy').then((m) => m.PolicyPage),
        canDeactivate: [(page: {confirmLeave?: () => Promise<boolean> | boolean}) => page.confirmLeave?.() ?? true],
      },
      {matcher: projectMatcher(['settings', 'lessons']), title: 'Project settings · baton', loadComponent: () => import('./pages/lessons/lessons').then((m) => m.LessonsPage)},
      // All projects: Live and History across the organization (D261).
      {path: 'live', title: 'Live · baton', loadComponent: () => import('./pages/live/live').then((m) => m.LivePage)},
      {path: 'live/in-use', title: 'In use · baton', loadComponent: () => import('./pages/in-use/in-use').then((m) => m.InUsePage)},
      {path: 'history', title: 'History · baton', loadComponent: () => import('./pages/history/history').then((m) => m.HistoryPage)},
      // Object pages keep their addresses.
      // An item's three tabs, each a route (D421): Details, its Run, its Changes.
      {path: 'items/:id', title: 'Work item · baton', data: {tab: 'details'}, loadComponent: () => import('./pages/item/item').then((m) => m.ItemPage)},
      {path: 'items/:id/run', title: 'Run · baton', data: {tab: 'run'}, loadComponent: () => import('./pages/item/item').then((m) => m.ItemPage)},
      {path: 'items/:id/changes', title: 'Changes · baton', data: {tab: 'changes'}, loadComponent: () => import('./pages/item/item').then((m) => m.ItemPage)},
      // Any run: an item's run as its item's Run tab, a run with no item under its own header.
      {path: 'runs/:run', title: 'Run · baton', loadComponent: () => import('./pages/run/run').then((m) => m.RunPage)},
      {path: 'plans/:id', title: 'Who does what · baton', data: {tab: 'who'}, loadComponent: () => import('./pages/plan/plan').then((m) => m.PlanPage)},
      {path: 'plans/:id/text', title: 'The plan · baton', data: {tab: 'text'}, loadComponent: () => import('./pages/plan/plan').then((m) => m.PlanPage)},
      {path: 'plans/:id/changes', title: 'Changes · baton', data: {tab: 'changes'}, loadComponent: () => import('./pages/plan/plan').then((m) => m.PlanPage)},
      {path: 'confirm/:id', title: 'Confirm a request · baton', loadComponent: () => import('./pages/confirm/confirm').then((m) => m.ConfirmPage)},
      // The organization: People, Teams, Agents and devices, Work types, Data requests and Sign-in.
      {path: 'org', pathMatch: 'full', redirectTo: 'org/people'},
      {path: 'org/people', title: 'People · baton', loadComponent: () => import('./pages/members/members').then((m) => m.MembersPage)},
      {path: 'org/teams', title: 'Teams · baton', loadComponent: () => import('./pages/teams/teams').then((m) => m.TeamsPage)},
      {path: 'org/teams/:team', title: 'Team · baton', loadComponent: () => import('./pages/teams/team').then((m) => m.TeamPage)},
      {
        path: 'org/devices',
        title: 'Agents and devices · baton',
        data: {scope: 'everyone'},
        loadComponent: () => import('./pages/devices/devices').then((m) => m.DevicesPage),
        // Whom to ask changed and not saved: leaving asks first.
        canDeactivate: [(page: {confirmLeave?: () => Promise<boolean> | boolean}) => page.confirmLeave?.() ?? true],
      },
      {path: 'org/data-requests', title: 'Data requests · baton', data: {scope: 'everyone'}, loadComponent: () => import('./pages/data-requests/data-requests').then((m) => m.DataRequestsPage)},
      {path: 'org/sign-in', title: 'Sign-in · baton', loadComponent: () => import('./pages/sign-in-settings/sign-in-settings').then((m) => m.SignInSettingsPage)},
      {path: 'org/work-types', title: 'Work types · baton', data: {tab: 'types'}, loadComponent: () => import('./pages/definitions/definitions').then((m) => m.DefinitionsPage)},
      {path: 'org/work-types/playbooks', title: 'Work types · baton', data: {tab: 'playbooks'}, loadComponent: () => import('./pages/definitions/definitions').then((m) => m.DefinitionsPage)},
      // The editor's routes before org/work-types/:key and the playbook's page, which would read new as a key or a namespace.
      {path: 'org/work-types/new', title: 'Add a type · baton', data: {kind: 'new-type'}, loadComponent: () => import('./pages/definitions/editor').then((m) => m.DefinitionEditor)},
      {path: 'org/work-types/playbooks/new', title: 'Publish a playbook · baton', data: {kind: 'new-playbook'}, loadComponent: () => import('./pages/definitions/editor').then((m) => m.DefinitionEditor)},
      {path: 'org/work-types/playbooks/:namespace/:name/publish', title: 'Publish a playbook version · baton', data: {kind: 'playbook'}, loadComponent: () => import('./pages/definitions/editor').then((m) => m.DefinitionEditor)},
      {path: 'org/work-types/:key/publish', title: 'Publish a template version · baton', data: {kind: 'type'}, loadComponent: () => import('./pages/definitions/editor').then((m) => m.DefinitionEditor)},
      // Before org/work-types/:key, which would read registry as a work type.
      {path: 'org/work-types/registry', title: 'Work types · baton', data: {tab: 'registry'}, loadComponent: () => import('./pages/definitions/definitions').then((m) => m.DefinitionsPage)},
      {path: 'org/work-types/playbooks/:namespace/:name', title: 'Playbook · baton', data: {kind: 'playbook'}, loadComponent: () => import('./pages/definitions/definition').then((m) => m.DefinitionPage)},
      {path: 'org/work-types/:key', title: 'Work type · baton', data: {kind: 'type'}, loadComponent: () => import('./pages/definitions/definition').then((m) => m.DefinitionPage)},
      {path: '**', title: 'Not found · baton', loadComponent: () => import('./pages/not-found/not-found').then((m) => m.NotFoundPage)},
    ],
  },
]);
