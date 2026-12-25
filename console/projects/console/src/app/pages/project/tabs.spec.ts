import {Type} from '@angular/core';
import {userEvent} from 'vitest/browser';
import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {expectNoAxeViolations, openAfterEscapes, session, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {ProjectMembersPage} from './members';
import {ProjectMilestonesPage} from './milestones';
import {ProjectOverviewPage} from './overview';
import {ProjectSettingsPage} from './settings';
import {ProjectSourcesPage} from './sources';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const milestone = (id: string, name: string, due: string, extra: object = {}) => ({id, project: {id: 'prj_eu', key: 'acme/eu-fee-launch'}, name, due_date: due, state: 'open', items_done: 2, items_total: 10, open_by_state: {backlog: 0, ready: 3, in_progress: 4, blocked: 0, in_review: 1}, overdue_items: 1, created_at: '2026-12-02T09:00:00Z', version: 1, ...extra});
const card = (id: string, title: string, extra: object = {}) => ({id, title, state: 'in_progress', overdue: false, blocked_by: [], due_date: null, responsible: {kind: 'person', member: ana, team: null, agent: null}, ...extra});
const board = {
  columns: [{state: 'in_progress', label: 'In progress', count: 4, limit: 3, over_limit: true}],
  lanes: [{key: 'mbr_ana', cells: [{state: 'in_progress', cards: [card('RS-1', 'EU fee benchmarks', {steps: {done: 5, counted: 8}})]}, {state: 'ready', cards: [card('RS-2', 'Interview two DE acquirers', {state: 'ready', overdue: true, due_date: '2026-12-20'})]}]}],
  limits_version: 3,
};

interface Fake {
  writes: {method: string; url: string; body: unknown}[];
  archive: 'refused' | 'ok';
  /** Whether saving the board limits fails: someone changed them since the page read them; `stale-empty` says so with no body. */
  limits?: 'stale' | 'stale-empty';
  /** A write baton has not answered yet, by the end of its address (":archive", "/v1/board/limits"): it stays pending. */
  held?: string;
}

async function serve(fixture: ComponentFixture<unknown>, fake: Fake) {
  for (let round = 0; round < 8; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const {url, method, body} = request.request;
      if (method !== 'GET') {
        if (fake.held && url.endsWith(fake.held)) continue;
        fake.writes.push({method, url, body});
        if (url.endsWith(':archive') && fake.archive === 'refused')
          request.flush({type: 'https://baton.firefly.dev/problems/work-in-flight', title: 'work in flight', status: 409, blocking: {claims: ['clm_1'], locks: [], runs: []}}, {status: 409, statusText: 'Conflict'});
        else if (url === '/v1/board/limits' && fake.limits === 'stale')
          request.flush({type: 'https://baton.firefly.dev/problems/stale-version', title: 'stale version', status: 412}, {status: 412, statusText: 'Precondition Failed'});
        else if (url === '/v1/board/limits' && fake.limits === 'stale-empty') request.flush(null, {status: 412, statusText: 'Precondition Failed'});
        else request.flush({});
        continue;
      }
      if (url === '/v1/reports/project-overview') request.flush({project: {id: 'prj_eu'}, milestones: [milestone('mst_pricing', 'Pricing proposal', '2027-01-15')], open_by_person: [{person: ana, items: 3, agents: [{agent: {id: 'agt_a', host_kind: 'mcp:claude-ai', label: 'Claude'}, items: 1}]}], unassigned_items: 0, unassigned_steps: 0});
      else if (url === '/v1/projects/prj_eu/note') request.flush({project: 'prj_eu', sections: [{section: 'current_state', text: {text: 'The benchmarks have DE and NL.', author: ana}, version: 7, updated_at: '2026-12-21T08:40:00Z', updated_by: {member: ana, agent: {id: 'agt_a', host_kind: 'mcp:claude-ai', label: 'Claude'}, device: null, session: null, trust: 'mcp_connector', at: '2026-12-21T08:40:00Z'}}]});
      else if (url === '/v1/projects/prj_eu/sources') request.flush([{id: 'bnd_1', project: 'prj_eu', path_prefix: '', source: {id: 'src_pricing', kind: 'documents', provider: 'sharepoint', normalized_url: 'acme.sharepoint.com/sites/pricing', display_url: 'Pricing'}}]);
      else if (url === '/v1/board') request.flush(board);
      else if (url === '/v1/reports/who') request.flush({generated_at: '2026-12-21T09:42:05Z', sessions: [{session: session({id: 'ses_ana', member: ana, project: {id: 'prj_eu', key: 'acme/eu-fee-launch'}}), step: null, claims: []}]});
      else if (url === '/v1/projects/prj_eu/milestones') request.flush({items: [milestone('mst_pricing', 'Pricing proposal', '2027-01-15'), milestone('mst_board', 'Board review', '2026-12-12', {state: 'done', items_done: 4, items_total: 4, overdue_items: 0, closed_at: '2026-12-12T17:00:00Z'})], next_cursor: null});
      else if (url === '/v1/projects/prj_eu') request.flush(project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', time_zone: 'Europe/Madrid', team_leads: [lea]}));
      else if (url === '/v1/projects/prj_eu/grants') request.flush([{member: lea, role: 'maintainer'}]);
      else if (url === '/v1/members') request.flush({items: [{id: 'mbr_ida', display_name: 'Ida Novak', kind: 'person', status: 'active', org_role: 'member', capabilities: [], version: 1}], next_cursor: null});
      else if (url === '/v1/claims') request.flush({items: [{id: 'clm_1', holder: {member: lea}, state: 'granted', resource: {kind: 'doc_part', uri: 'x/EU fee report.docx', part: {scheme: 'heading', path: ['2 Market size']}, branches: '**'}}], next_cursor: null});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render<T>(page: Type<T>, role: 'maintainer' | 'contributor' = 'maintainer', fake: Fake = {writes: [], archive: 'ok'}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('member'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', your_role: role, time_zone: 'Europe/Madrid', team_leads: [lea]})], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(page);
  fixture.componentRef.setInput('org', 'acme');
  fixture.componentRef.setInput('project', 'eu-fee-launch');
  await serve(fixture as ComponentFixture<unknown>, fake);
  return {fixture, element: fixture.nativeElement as HTMLElement, fake, again: () => serve(fixture as ComponentFixture<unknown>, fake)};
}

describe('Project overview', () => {
  it('is the project’s front page: who owns it, then three answers that lead into Work and Live, then the note', async () => {
    const {element} = await render(ProjectOverviewPage);
    expect(visibleText(element.querySelector('.trail') as HTMLElement)).toBe('Project overview');
    expect(element.querySelector('.tabs')).toBeNull();
    expect(visibleText(element.querySelector('.idline') as HTMLElement)).toBe('Active Owned by the Payments team · Maintained by Lea Park · Due dates in Madrid time');
    const answers = [...element.querySelectorAll('.ov .card')] as HTMLElement[];
    expect(answers.map((card) => visibleText(card.querySelector('h2') as HTMLElement))).toEqual(['Where it stands', 'Right now', 'In the way']);
    expect(visibleText(answers[0].querySelector('.meta') as HTMLElement)).toBe('Next milestone: Pricing proposal, Jan 15');
    expect(visibleText(answers[0].querySelector('.big') as HTMLElement)).toBe('2 of 10 done');
    // Said once: the meter under it draws only its bar.
    expect(visibleText(answers[0]).split('2 of 10 done').length - 1).toBe(1);
    expect(visibleText(answers[1].querySelector('.big') as HTMLElement)).toBe('1 person and 1 agent');
    expect([...answers[2].querySelectorAll('li')].map((li) => visibleText(li as HTMLElement))).toEqual(['Interview two DE acquirers was due Dec 20.', 'In progress holds 4, over its limit of 3.']);
    // Each answer's button names the module it opens; the Overview lists no people and no work.
    expect(answers.map((card) => [visibleText(card.querySelector('footer a') as HTMLElement), card.querySelector('footer a')?.getAttribute('href')?.split('?')[0]])).toEqual([
      ['Open Work', '/projects/acme/eu-fee-launch/work'],
      ['Open Live', '/projects/acme/eu-fee-launch/live'],
      ['Open Work', '/projects/acme/eu-fee-launch/work'],
    ]);
    expect(element.querySelector('.who-list')).toBeNull();
    expect(visibleText(element.querySelector('.ov-note .note-text') as HTMLElement)).toBe('The benchmarks have DE and NL.');
    await expectNoAxeViolations(element);
  });

  it('keeps the handoff note inside its card on a phone, its footer sentence wrapping', async () => {
    const {fixture, element} = await render(ProjectOverviewPage);
    // A 390 px phone with the page's 16 px margins leaves 358 px for the card.
    Object.assign(element.style, {display: 'block', width: '358px'});
    await fixture.whenStable();
    const card = element.querySelector('.ov-note') as HTMLElement;
    const padding = parseFloat(getComputedStyle(card).paddingRight);
    const inside = card.getBoundingClientRect().right - padding;
    const parts = [...card.querySelectorAll(':scope > *, .note-text, footer .meta')].map((part) => [part.tagName.toLowerCase() + (part.className ? '.' + part.className : ''), Math.round(part.getBoundingClientRect().right) <= Math.round(inside)]);
    expect(parts.filter(([, fits]) => !fits)).toEqual([]);
  });
});

describe('Project milestones', () => {
  it('lists open milestones first with their meters and closed ones after, and asks why before closing one with open items', async () => {
    const {element, fake, again} = await render(ProjectMilestonesPage);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('1 open milestone, the next due Jan 15 in Madrid time');
    const rows = [...element.querySelectorAll('.ms-list .row-item')] as HTMLElement[];
    expect(rows.map((row) => visibleText(row.querySelector('.row-link') as HTMLElement))).toEqual(['Pricing proposal', 'Board review']);
    expect(visibleText(rows[1].querySelector('[data-label="Due"]') as HTMLElement)).toBe('Dec 12, closed Dec 12');
    (rows[0].querySelector('.row-link') as HTMLButtonElement).click();
    await again();
    expect(visibleText(element.querySelector('bt-sheet .facts dd') as HTMLElement)).toBe('3 ready, 4 in progress, 1 in review');
    [...element.querySelectorAll<HTMLButtonElement>('bt-sheet button')].find((button) => button.textContent?.includes('Close milestone'))!.click();
    await again();
    const dialog = element.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    expect(visibleText(dialog.querySelector('h1') as HTMLElement)).toBe('Close Pricing proposal with 8 items still open?');
    expect(fake.writes).toEqual([]);
  });
});

describe('Project sources', () => {
  // AC-514 (in part: no policy editor): each kind of place gets a complete bind command
  it('shows a complete bind command for each kind of place, with the kind the CLI requires and an address it accepts', async () => {
    const {element, again} = await render(ProjectSourcesPage);
    [...element.querySelectorAll<HTMLButtonElement>('.page-head button')].find((button) => visibleText(button) === 'Add a source')!.click();
    await again();
    const command = () => element.querySelector('bt-sheet bt-command code')!.textContent;
    const shown: string[] = [];
    for (const kind of element.querySelectorAll<HTMLInputElement>('bt-sheet input[name="source-kind"]')) {
      kind.click();
      await again();
      shown.push(command()!);
    }
    expect(shown).toEqual([
      'baton source bind https://acme.sharepoint.com/sites/pricing --kind documents --project acme/eu-fee-launch',
      'baton source bind urn:baton:folder:pricing-share --kind folder --name "Pricing share" --project acme/eu-fee-launch',
      'baton source bind bigquery://acme-analytics/sales --kind dataset --project acme/eu-fee-launch',
      'baton source bind urn:baton:corpus:eu-fee-benchmarks --kind corpus --name "EU fee benchmarks" --project acme/eu-fee-launch',
      'baton source bind https://github.com/acme/fee-engine --kind git --project acme/eu-fee-launch',
    ]);
  });
});

describe('Project members', () => {
  it('closes the grant dialog on Escape, except while it grants', async () => {
    const fake: Fake = {writes: [], archive: 'ok', held: '/grants/mbr_ida'};
    const {element, again} = await render(ProjectMembersPage, 'maintainer', fake);
    const dialog = element.querySelector('dialog[aria-labelledby="mb-grant-t"]') as HTMLDialogElement;
    const ask = async () => {
      [...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Grant a role')!.click();
      await again();
      await userEvent.type(dialog.querySelector('textarea')!, 'Audits the fee schedule before the board.');
    };
    await ask();
    await userEvent.keyboard('{Escape}');
    expect(dialog.open).toBe(false);
    await ask();
    await userEvent.click(dialog.querySelector('button[type="submit"]')!);
    await again();
    expect(await openAfterEscapes(dialog)).toBe(true);
  });
});

describe('Project settings', () => {
  it('shows what changed in the save bar and saves the limits as a whole set with the version read', async () => {
    const {element, fake, again} = await render(ProjectSettingsPage);
    expect(element.querySelector('.savebar')).toBeNull();
    const inProgress = [...element.querySelectorAll<HTMLInputElement>('.limits input')][1];
    inProgress.value = '4';
    inProgress.dispatchEvent(new Event('input'));
    await again();
    expect(visibleText(element.querySelector('.savebar .grow') as HTMLElement)).toBe('You changed the In progress limit from 3 to 4.');
    [...element.querySelectorAll<HTMLButtonElement>('.savebar button')].find((button) => button.textContent?.includes('Save changes'))!.click();
    await again();
    expect(fake.writes).toEqual([{method: 'PUT', url: '/v1/board/limits', body: {columns: [{state: 'in_progress', limit: 4}], base_version: 3}}]);
  });

  it('keeps keyboard focus on Save changes while it saves and after the save fails, so the person can try again', async () => {
    const fake: Fake = {writes: [], archive: 'ok', limits: 'stale'};
    const {fixture, element, again} = await render(ProjectSettingsPage, 'maintainer', fake);
    const inProgress = [...element.querySelectorAll<HTMLInputElement>('.limits input')][1];
    inProgress.value = '4';
    inProgress.dispatchEvent(new Event('input'));
    await again();
    const save = [...element.querySelectorAll<HTMLButtonElement>('.savebar button')].find((button) => button.textContent?.includes('Save changes'))!;
    save.focus();
    await userEvent.keyboard('{Enter}');
    fixture.detectChanges();
    // While it saves: still focused, saying so, and looking disabled without being disabled.
    expect([document.activeElement === save, visibleText(save), save.disabled, save.getAttribute('aria-disabled')]).toEqual([true, 'Saving…', false, 'true']);
    await again();
    expect(fake.writes.map((write) => `${write.method} ${write.url}`)).toEqual(['PUT /v1/board/limits']);
    expect(visibleText(element.querySelector('.savebar .error') as HTMLElement)).not.toBe('');
    expect([document.activeElement === save, visibleText(save), save.getAttribute('aria-disabled')]).toEqual([true, 'Save changes', null]);
  });

  it('holds Discard while Save changes saves, focus staying on Save changes, and offers it again after a refusal', async () => {
    const fake: Fake = {writes: [], archive: 'ok', limits: 'stale'};
    const {fixture, element, again} = await render(ProjectSettingsPage, 'maintainer', fake);
    const inProgress = [...element.querySelectorAll<HTMLInputElement>('.limits input')][1];
    inProgress.value = '4';
    inProgress.dispatchEvent(new Event('input'));
    await again();
    const [discard, save] = [...element.querySelectorAll<HTMLButtonElement>('.savebar button')];
    expect([visibleText(discard), visibleText(save)]).toEqual(['Discard', 'Save changes']);
    save.focus();
    await userEvent.keyboard('{Enter}');
    fixture.detectChanges();
    expect([discard.disabled, visibleText(save), document.activeElement === save]).toEqual([true, 'Saving…', true]);
    await again();
    expect([discard.disabled, visibleText(save), document.activeElement === save]).toEqual([false, 'Save changes', true]);
  });

  it('says someone changed the limits and offers a reload when baton refuses the stale version with no problem detail', async () => {
    const fake: Fake = {writes: [], archive: 'ok', limits: 'stale-empty'};
    const {element, again} = await render(ProjectSettingsPage, 'maintainer', fake);
    const inProgress = [...element.querySelectorAll<HTMLInputElement>('.limits input')][1];
    inProgress.value = '4';
    inProgress.dispatchEvent(new Event('input'));
    await again();
    [...element.querySelectorAll<HTMLButtonElement>('.savebar button')].find((button) => button.textContent?.includes('Save changes'))!.click();
    await again();
    expect(fake.writes.map((write) => `${write.method} ${write.url}`)).toEqual(['PUT /v1/board/limits']);
    expect(visibleText(element.querySelector('.savebar .error') as HTMLElement)).toBe('Someone changed this while you were reading. Reload the page to see the current version.');
  });

  it('groups the board limits under their own legend, the hint under it, four fields in one row with each label above', async () => {
    const {element} = await render(ProjectSettingsPage);
    const group = [...element.querySelectorAll('fieldset fieldset')].find((one) => visibleText(one.querySelector('legend')) === 'Work board limits') as HTMLFieldSetElement;
    expect(group).toBeTruthy();
    const hint = group.querySelector('.hint') as HTMLElement;
    expect(visibleText(hint)).toBe('A column over its limit warns; it never stops a move.');
    expect(hint.getBoundingClientRect().top).toBeGreaterThanOrEqual(group.querySelector('legend')!.getBoundingClientRect().bottom);
    const inputs = [...group.querySelectorAll('input')];
    expect(new Set(inputs.map((input) => Math.round(input.getBoundingClientRect().top))).size).toBe(1);
    expect(inputs[0].getBoundingClientRect().top).toBeGreaterThan(hint.getBoundingClientRect().bottom);
    for (const input of inputs) {
      const label = input.closest('label')!;
      expect(label.firstChild!.textContent!.trim().length).toBeGreaterThan(0);
      expect(input.getBoundingClientRect().width).toBeLessThanOrEqual(128);
    }
  });

  it('refuses to archive while work is live and names each thing', async () => {
    const fake: Fake = {writes: [], archive: 'refused'};
    const {element, again} = await render(ProjectSettingsPage, 'maintainer', fake);
    [...element.querySelectorAll<HTMLButtonElement>('.danger-zone button')][0].click();
    await again();
    const dialog = element.querySelector('dialog[aria-labelledby="ar-t"]') as HTMLDialogElement;
    const why = dialog.querySelector('textarea') as HTMLTextAreaElement;
    why.value = 'Launch moved to Q2; keeping the study.';
    why.dispatchEvent(new Event('input'));
    await again();
    (dialog.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await again();
    expect(visibleText(dialog.querySelector('bt-banner') as HTMLElement)).toContain('Not yet: 1 thing is live here');
    expect([...dialog.querySelectorAll('.consequences li')].map((li) => visibleText(li as HTMLElement))).toEqual(['Lea Park’s claim on 2 Market size in EU fee report.docx']);
  });

  it('closes the archive dialog on Escape, except while it archives', async () => {
    const fake: Fake = {writes: [], archive: 'ok', held: ':archive'};
    const {element, again} = await render(ProjectSettingsPage, 'maintainer', fake);
    const dialog = element.querySelector('dialog[aria-labelledby="ar-t"]') as HTMLDialogElement;
    const ask = async () => {
      [...element.querySelectorAll<HTMLButtonElement>('.danger-zone button')][0].click();
      await again();
      await userEvent.type(dialog.querySelector('textarea')!, 'Launch moved to Q2; keeping the study.');
    };
    await ask();
    await userEvent.keyboard('{Escape}');
    expect(dialog.open).toBe(false);
    await ask();
    await userEvent.click(dialog.querySelector('button[type="submit"]')!);
    await again();
    expect(await openAfterEscapes(dialog)).toBe(true);
  });

  it('keeps a pending save bar’s Save changes as it is while the project archives behind the dialog', async () => {
    const fake: Fake = {writes: [], archive: 'ok', held: ':archive'};
    const {element, again} = await render(ProjectSettingsPage, 'maintainer', fake);
    const inProgress = [...element.querySelectorAll<HTMLInputElement>('.limits input')][1];
    inProgress.value = '4';
    inProgress.dispatchEvent(new Event('input'));
    await again();
    [...element.querySelectorAll<HTMLButtonElement>('.danger-zone button')][0].click();
    await again();
    const dialog = element.querySelector('dialog[aria-labelledby="ar-t"]') as HTMLDialogElement;
    const why = dialog.querySelector('textarea') as HTMLTextAreaElement;
    why.value = 'Launch moved to Q2; keeping the study.';
    why.dispatchEvent(new Event('input'));
    await again();
    (dialog.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await again();
    const archive = dialog.querySelector('button[type="submit"]') as HTMLButtonElement;
    expect([visibleText(archive), archive.getAttribute('aria-disabled')]).toEqual(['Archiving…', 'true']);
    // Behind the dialog the save bar still offers the change it holds: nothing of it is being saved.
    const save = [...element.querySelectorAll<HTMLButtonElement>('.savebar button')].find((button) => button.classList.contains('primary'))!;
    expect([visibleText(save), save.getAttribute('aria-disabled'), save.getAttribute('aria-busy')]).toEqual(['Save changes', null, null]);
  });

  it('keeps the archive dialog’s buttons as they are while the save bar saves', async () => {
    const fake: Fake = {writes: [], archive: 'ok', held: '/v1/board/limits'};
    const {element, again} = await render(ProjectSettingsPage, 'maintainer', fake);
    const inProgress = [...element.querySelectorAll<HTMLInputElement>('.limits input')][1];
    inProgress.value = '4';
    inProgress.dispatchEvent(new Event('input'));
    await again();
    [...element.querySelectorAll<HTMLButtonElement>('.savebar button')].find((button) => button.textContent?.includes('Save changes'))!.click();
    await again();
    [...element.querySelectorAll<HTMLButtonElement>('.danger-zone button')][0].click();
    await again();
    const dialog = element.querySelector('dialog[aria-labelledby="ar-t"]') as HTMLDialogElement;
    const [keep, archive] = [...dialog.querySelectorAll<HTMLButtonElement>('.actions button')];
    // Nothing is archiving: the way out is open and the action keeps its name.
    expect([visibleText(keep), keep.disabled]).toEqual(['Keep it active', false]);
    expect([visibleText(archive), archive.getAttribute('aria-busy')]).toEqual(['Archive the project', null]);
  });

  it('shows a contributor the form read-only, with who changes it', async () => {
    const {element} = await render(ProjectSettingsPage, 'contributor');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Lea Park, its maintainer, changes these');
    expect([...element.querySelectorAll('fieldset')].every((fieldset) => (fieldset as HTMLFieldSetElement).disabled)).toBe(true);
    expect(element.querySelector('.danger-zone')).toBeNull();
  });

  // AC-514 (in part: the settings' policy line): the project's policy is shown with a link to its editor.
  it('names the project policy with a link that opens its editor, the claim rules', async () => {
    const {element} = await render(ProjectSettingsPage);
    const term = [...element.querySelectorAll<HTMLElement>('dl.facts dt')].find((dt) => visibleText(dt) === 'Project policy')!;
    const editor = term.nextElementSibling!.querySelector('a')!;
    expect(visibleText(editor)).toBe('Open the claim rules');
    expect(new URL(editor.href).pathname).toBe('/projects/acme/eu-fee-launch/settings/claim-rules');
  });
});
