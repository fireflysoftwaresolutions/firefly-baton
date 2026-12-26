import {Component, signal, viewChild} from '@angular/core';
import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {Router} from '@angular/router';
import {userEvent} from 'vitest/browser';
import {ToastOutlet, Toasts, type Me, type Team} from 'baton-ui';
import {expectNoAxeViolations, openAfterEscapes, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {NewProjectDialog} from './new-project-dialog';

const lead = (id: string, name: string) => ({member: {id, display_name: name}, role: 'lead' as const});
const payments: Team = {id: 'team_payments', name: 'Payments', archived: false, version: 1, members: [lead('mbr_lea', 'Lea Park'), {member: {id: 'mbr_ana', display_name: 'Ana Ruiz'}, role: 'member'}]} as Team;
const ledger: Team = {id: 'team_ledger', name: 'Ledger', archived: false, version: 1, members: [lead('mbr_cara', 'Cara Lind')]} as Team;

@Component({imports: [NewProjectDialog, ToastOutlet], template: `<bt-new-project-dialog [team]="team()" /><bt-toasts />`})
class Host {
  readonly team = signal<Team | null>(payments);
  readonly dialog = viewChild.required(NewProjectDialog);
}

interface Reply {
  status: number;
  body: unknown;
}

/** Answers the dialog's reads and its create, and records what it posted. */
async function serve(fixture: ComponentFixture<Host>, posts: unknown[], create: Reply = {status: 201, body: project('acme/fee-pricing-study-2026', 'Fee pricing study 2026')}): Promise<void> {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const url = request.request.url;
      if (url === '/v1/projects' && request.request.method === 'POST') {
        posts.push(request.request.body);
        request.flush(create.body as object, {status: create.status, statusText: create.status === 201 ? 'Created' : 'Error'});
      } else if (url === '/v1/projects') request.flush({items: [], next_cursor: null});
      else if (url === '/v1/item-types') request.flush([{key: 'task', name: 'Task', hidden: false}, {key: 'research', name: 'Research', hidden: false}, {key: 'old', name: 'Old kind', hidden: true}]);
      else if (url === '/v1/teams') request.flush({items: [payments, ledger], next_cursor: null});
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(reader: Me, team: Team | null) {
  TestBed.configureTestingModule({providers: consoleProviders([{path: 'projects/:org/:project', children: []}, {path: 'inbox', children: []}])});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', {...reader, organization: {...reader.organization, time_zone: 'Europe/Madrid'}});
  await signedIn;
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.team.set(team);
  await fixture.whenStable();
  fixture.componentInstance.dialog().open();
  const posts: unknown[] = [];
  await serve(fixture, posts);
  const dialog = (fixture.nativeElement as HTMLElement).querySelector('dialog')!;
  return {fixture, dialog, posts};
}

const field = (dialog: HTMLElement, label: string) => [...dialog.querySelectorAll<HTMLInputElement | HTMLSelectElement>('input, select')].find((one) => visibleText(one.labels?.[0] ?? null).startsWith(label))!;
const button = (dialog: HTMLElement, name: string) => [...dialog.querySelectorAll<HTMLButtonElement>('button')].find((one) => visibleText(one) === name)!;

describe('NewProjectDialog', () => {
  it('creates a project for the team from its name, key and defaults, with no repository, and opens it', async () => {
    const {fixture, dialog, posts} = await render(me('member'), payments);
    expect(visibleText(dialog.querySelector('h1'))).toBe('New project for the Payments team');
    expect(dialog.querySelector('select[id$="-team"]')).toBeNull();
    expect(button(dialog, 'Create project').disabled).toBe(true);
    await userEvent.fill(field(dialog, 'Name'), 'Fee pricing study 2026');
    // The key follows the name until the person edits it.
    expect(field(dialog, 'Key').value).toBe('acme/fee-pricing-study-2026');
    expect(visibleText(dialog.querySelector('.hint'))).toBe('In its links and commands, such as baton board --project acme/fee-pricing-study-2026. It cannot change later.');
    expect((field(dialog, 'Time zone') as HTMLSelectElement).selectedOptions[0].text).toBe('Europe/Madrid (Acme’s)');
    expect([...(field(dialog, 'New work items are') as HTMLSelectElement).options].map((one) => one.text)).toEqual(['Task', 'Research']);
    expect(visibleText(dialog.querySelector('p.lead'))).toBe(
      'You and the other leads of the Payments team are its maintainers, and its members are contributors. Add its sources next: a document library, a dataset, a folder or a repository.',
    );
    await expectNoAxeViolations(dialog);
    await userEvent.click(button(dialog, 'Create project'));
    await serve(fixture, posts);
    expect(posts).toEqual([
      {key: 'acme/fee-pricing-study-2026', name: 'Fee pricing study 2026', team: 'team_payments', visibility: 'organization', time_zone: 'Europe/Madrid', default_item_type: 'task', open_to_take_default: false},
    ]);
    expect(dialog.open).toBe(false);
    expect(TestBed.inject(Router).url).toBe('/projects/acme/fee-pricing-study-2026');
    expect(TestBed.inject(Toasts).message()?.text).toBe('Created Fee pricing study 2026. Add its sources next, on its Sources page.');
  });

  it('stays open on Escape while it creates the project', async () => {
    const {fixture, dialog} = await render(me('member'), payments);
    await userEvent.fill(field(dialog, 'Name'), 'Fee pricing study 2026');
    await userEvent.click(button(dialog, 'Create project'));
    await fixture.whenStable();
    // baton has not answered the create yet.
    http().expectOne((request) => request.method === 'POST' && request.url === '/v1/projects');
    expect(await openAfterEscapes(dialog)).toBe(true);
  });

  it('keeps an edited key, says how to write a valid one when the field is left, and names a taken one', async () => {
    const {fixture, dialog, posts} = await render(me('member'), payments);
    await userEvent.fill(field(dialog, 'Key'), 'acme/Fee Study');
    await userEvent.fill(field(dialog, 'Name'), 'Fee pricing study 2026');
    expect(field(dialog, 'Key').value).toBe('acme/Fee Study');
    expect(visibleText(dialog.querySelector('.field .error'))).toBe('Use lowercase letters, digits, dots, dashes and underscores, as acme/fee-pricing.');
    expect(field(dialog, 'Key').getAttribute('aria-invalid')).toBe('true');
    expect(button(dialog, 'Create project').disabled).toBe(true);
    await userEvent.fill(field(dialog, 'Key'), 'acme/fee-pricing');
    expect(dialog.querySelector('.field .error')).toBeNull();
    await userEvent.click(button(dialog, 'Create project'));
    await serve(fixture, posts, {status: 409, body: {type: 'https://baton.firefly.dev/problems/conflict', title: 'conflict', status: 409}});
    expect(visibleText(dialog.querySelector('.field .error'))).toBe('acme/fee-pricing is taken by another project. Pick another key.');
    expect(document.activeElement).toBe(field(dialog, 'Key'));
    // What was typed is kept.
    expect(field(dialog, 'Name').value).toBe('Fee pricing study 2026');
    expect(dialog.open).toBe(true);
  });

  it('asks an admin which team the project is for, and names no team in the title', async () => {
    const {fixture, dialog, posts} = await render({...me('admin'), member: {...me('admin').member!, id: 'mbr_omar', display_name: 'Omar Haddad'}}, null);
    expect(visibleText(dialog.querySelector('h1'))).toBe('New project');
    const team = field(dialog, 'Team') as HTMLSelectElement;
    expect([...team.options].map((one) => one.text)).toEqual(['Ledger', 'Payments']);
    await userEvent.selectOptions(team, 'team_payments');
    await userEvent.fill(field(dialog, 'Name'), 'Fee pricing study 2026');
    expect(visibleText(dialog.querySelector('p.lead'))).toContain('The leads of the Payments team are its maintainers');
    await userEvent.click([...dialog.querySelectorAll<HTMLInputElement>('input[type="radio"]')].find((one) => one.value === 'team')!);
    await userEvent.click(button(dialog, 'Create project'));
    await serve(fixture, posts);
    expect(posts[0]).toMatchObject({team: 'team_payments', visibility: 'team'});
  });

  it('says nothing was created when baton does not answer, and keeps the form', async () => {
    const {fixture, dialog, posts} = await render(me('member'), payments);
    await userEvent.fill(field(dialog, 'Name'), 'Fee pricing study 2026');
    await userEvent.click(button(dialog, 'Create project'));
    await serve(fixture, posts, {status: 0, body: null});
    expect(visibleText(dialog.querySelector('.failed'))).toBe('baton did not answer, so no project was created. Try again.');
    expect(field(dialog, 'Name').value).toBe('Fee pricing study 2026');
  });
});
