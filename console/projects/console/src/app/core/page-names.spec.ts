import {pageName} from './page-names';

describe('the name of the page sign-in leads back to', () => {
  it('names each module of a project, whatever its key', () => {
    expect(pageName('/projects/acme/payments')).toBe('the project overview');
    expect(pageName('/projects/acme/payments/live?group=device')).toBe('Live');
    expect(pageName('/projects/acme/payments/live/in-use')).toBe('In use');
    expect(pageName('/projects/acme/payments/work')).toBe('Work');
    expect(pageName('/projects/acme/payments/work/plans')).toBe('Plans');
    expect(pageName('/projects/gitlab.com/group/repo/history')).toBe('History');
    expect(pageName('/projects/acme/payments/settings/claim-rules')).toBe('Project settings');
  });

  it('names the reader’s own pages, All projects and the organization’s pages', () => {
    expect(pageName('/inbox')).toBe('your inbox');
    expect(pageName('/my-work')).toBe('My work');
    expect(pageName('/my-agents')).toBe('My agents');
    expect(pageName('/live')).toBe('Live');
    expect(pageName('/history?from=plan:P-1')).toBe('History');
    expect(pageName('/org/people')).toBe('People');
    expect(pageName('/org/sign-in')).toBe('Sign-in');
    expect(pageName('/items/RS-ii8vx2k4m9pq')).toBe('the work item');
    expect(pageName('/plans/P-ii8hmdz02jjq/text')).toBe('the plan');
  });

  it('falls back to your inbox, the console’s home, for a page it does not know', () => {
    expect(pageName('/somewhere/else')).toBe('your inbox');
  });

  it('reads an escaped project path, and one with a bare percent sign as a page it does not know, never an error', () => {
    // return_to comes from the sign-in link: "100%" in it is no escape, so the path names no project.
    expect(pageName('/projects/acme/pay%2Dments/live')).toBe('Live');
    expect(pageName('/projects/acme/growth-100%/live')).toBe('your inbox');
  });
});
