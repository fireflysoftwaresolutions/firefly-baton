import {inject} from '@angular/core';
import {CanActivateFn, Router, Routes} from '@angular/router';
import {ConsoleSession} from './core/session';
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

export const routes: Routes = [
  {path: 'sign-in', title: 'Sign in · baton', loadComponent: () => import('./sign-in/sign-in').then((m) => m.SignIn)},
  {path: 'choose-organization', title: 'Choose an organization · baton', loadComponent: () => import('./sign-in/choose-organization').then((m) => m.ChooseOrganization)},
  {path: 'step-up-done', title: 'Signed in again · baton', loadComponent: () => import('./pages/step-up-done/step-up-done').then((m) => m.StepUpDone)},
  // A gate like sign-in, behind sign-in: the code to compare and nothing of the console around it to click away to.
  {path: 'device', title: 'Sign in a device · baton', canActivate: [signedIn], loadComponent: () => import('./pages/device/device').then((m) => m.DevicePage)},
  {
    path: '',
    component: Shell,
    canActivate: [signedIn],
    children: [
      {path: '', pathMatch: 'full', redirectTo: 'board'},
      {path: 'board', title: 'Board · baton', loadComponent: () => import('./pages/board/board').then((m) => m.BoardPage)},
      // routes: claims map and trace
      {path: 'p/:owner/:repo/claims', title: 'Claims map · baton', loadComponent: () => import('./pages/claims-map/claims-map').then((m) => m.ClaimsMapPage)},
      {path: 'trace', title: 'Trace · baton', loadComponent: () => import('./pages/trace/trace').then((m) => m.TraceExplorerPage)},
      // routes: project, items, item and plans
      {path: 'p/:owner/:repo', pathMatch: 'full', title: 'Overview · baton', loadComponent: () => import('./pages/project/overview').then((m) => m.ProjectOverviewPage)},
      {path: 'p/:owner/:repo/milestones', title: 'Milestones · baton', loadComponent: () => import('./pages/project/milestones').then((m) => m.ProjectMilestonesPage)},
      {path: 'p/:owner/:repo/members', title: 'Project members · baton', loadComponent: () => import('./pages/project/members').then((m) => m.ProjectMembersPage)},
      {path: 'p/:owner/:repo/sources', title: 'Sources · baton', loadComponent: () => import('./pages/project/sources').then((m) => m.ProjectSourcesPage)},
      {path: 'p/:owner/:repo/settings', title: 'Project settings · baton', loadComponent: () => import('./pages/project/settings').then((m) => m.ProjectSettingsPage)},
      {path: 'p/:owner/:repo/work', title: 'Work · baton', loadComponent: () => import('./pages/work/work').then((m) => m.WorkPage)},
      {path: 'work', title: 'My work · baton', loadComponent: () => import('./pages/work/work').then((m) => m.WorkPage)},
      {path: 'p/:owner/:repo/items', title: 'Work list · baton', loadComponent: () => import('./pages/items/items').then((m) => m.ItemsPage)},
      {path: 'items/:id', title: 'Work item · baton', loadComponent: () => import('./pages/item/item').then((m) => m.ItemPage)},
      {path: 'p/:owner/:repo/plans', title: 'Plans · baton', loadComponent: () => import('./pages/plans/plans').then((m) => m.PlansPage)},
      {path: 'plans/:id', title: 'Who does what · baton', data: {tab: 'who'}, loadComponent: () => import('./pages/plan/plan').then((m) => m.PlanPage)},
      {path: 'plans/:id/text', title: 'The plan · baton', data: {tab: 'text'}, loadComponent: () => import('./pages/plan/plan').then((m) => m.PlanPage)},
      {path: 'plans/:id/changes', title: 'Changes · baton', data: {tab: 'changes'}, loadComponent: () => import('./pages/plan/plan').then((m) => m.PlanPage)},
      // routes: policy and data requests
      {
        path: 'p/:owner/:repo/policy',
        title: 'Policy · baton',
        loadComponent: () => import('./pages/policy/policy').then((m) => m.PolicyPage),
        canDeactivate: [(page: {confirmLeave?: () => Promise<boolean> | boolean}) => page.confirmLeave?.() ?? true],
      },
      {path: 'data-requests', title: 'Data requests · baton', loadComponent: () => import('./pages/data-requests/data-requests').then((m) => m.DataRequestsPage)},
      // routes: inbox, confirm a request and lessons
      {path: 'inbox', title: 'Inbox · baton', loadComponent: () => import('./pages/inbox/inbox').then((m) => m.InboxPage)},
      {path: 'inbox/:id', title: 'Inbox · baton', loadComponent: () => import('./pages/inbox/inbox').then((m) => m.InboxPage)},
      {path: 'confirm/:id', title: 'Confirm a request · baton', loadComponent: () => import('./pages/confirm/confirm').then((m) => m.ConfirmPage)},
      {path: 'p/:owner/:repo/lessons', title: 'Lessons to confirm · baton', loadComponent: () => import('./pages/lessons/lessons').then((m) => m.LessonsPage)},
      // routes: devices and members
      {path: 'teams', title: 'Teams · baton', loadComponent: () => import('./pages/teams/teams').then((m) => m.TeamsPage)},
      {path: 'teams/:team', title: 'Team · baton', loadComponent: () => import('./pages/teams/team').then((m) => m.TeamPage)},
      {path: 'members', title: 'Members · baton', loadComponent: () => import('./pages/members/members').then((m) => m.MembersPage)},
      {path: 'devices', title: 'Devices and connectors · baton', loadComponent: () => import('./pages/devices/devices').then((m) => m.DevicesPage)},
      // routes: types and playbooks, read only (the publishing editor waits)
      {path: 'definitions', title: 'Types and playbooks · baton', data: {tab: 'types'}, loadComponent: () => import('./pages/definitions/definitions').then((m) => m.DefinitionsPage)},
      {path: 'definitions/playbooks', title: 'Playbooks · baton', data: {tab: 'playbooks'}, loadComponent: () => import('./pages/definitions/definitions').then((m) => m.DefinitionsPage)},
      {path: 'definitions/types/:key', title: 'Work item type · baton', data: {kind: 'type'}, loadComponent: () => import('./pages/definitions/definition').then((m) => m.DefinitionPage)},
      {path: 'definitions/playbooks/:namespace/:name', title: 'Playbook · baton', data: {kind: 'playbook'}, loadComponent: () => import('./pages/definitions/definition').then((m) => m.DefinitionPage)},
      {path: '**', title: 'Not found · baton', loadComponent: () => import('./pages/not-found/not-found').then((m) => m.NotFoundPage)},
    ],
  },
];
