import {TestBed} from '@angular/core/testing';
import {page, userEvent} from 'vitest/browser';
import {Toasts, type Me, type Member, type Organization, type SurfaceContact} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {SurfacesSection} from './surfaces-section';

const person = (id: string, display_name: string, org_role: Member['org_role'] = 'admin'): Member => ({id, kind: 'person', status: 'active', org_role, display_name, version: 1});
const admins = [person('mbr_omar', 'Omar Haddad'), person('mbr_lea', 'Lea Park')];
const organization = (contact: SurfaceContact = {setting: 'nobody', text: null}, surfaces = {claude_connectors: true, chatgpt_app: false, api_tokens: true}): Organization => ({
  ...me().organization,
  surfaces,
  surface_contact: contact,
  version: 3,
});

/** An admin's console session signed in 10 minutes ago (fresh), or 2 hours ago. */
function reader(role: 'admin' | 'member', fresh = true): Me {
  const base = me(role);
  return {
    ...base,
    principal: {...base.principal, kind: 'console', signed_in_at: fresh ? '2026-12-21T09:32:05Z' : '2026-12-21T07:10:00Z', admin_until: role === 'admin' && fresh ? '2026-12-21T09:47:05Z' : null},
  };
}

async function render(mode: 'manage' | 'read', options: {role?: 'admin' | 'member'; fresh?: boolean; org?: Organization; people?: readonly Member[]} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', reader(options.role ?? 'admin', options.fresh ?? true));
  await signedIn;
  const fixture = TestBed.createComponent(SurfacesSection);
  fixture.componentRef.setInput('mode', mode);
  fixture.componentRef.setInput('organization', options.org ?? organization());
  fixture.componentRef.setInput('admins', options.people ?? admins);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const card = (name: string) => [...element.querySelectorAll<HTMLElement>(".choice .opt")].find((one) => visibleText(one.querySelector('b')).startsWith(name))!;
  const pick = async (name: string) => {
    await userEvent.click(card(name).querySelector('input')!);
    await fixture.whenStable();
  };
  const dialog = () => element.querySelector<HTMLDialogElement>('bt-reason-dialog dialog')!;
  return {fixture, element, card, pick, dialog};
}

/** Lets the save's promise chain and change detection settle after an answer. */
async function settle(fixture: {whenStable(): Promise<unknown>}) {
  for (let round = 0; round < 3; round++) {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }
}

/** Answers the PATCH the save sends and returns it. */
function patched(status = 200, body: unknown = null) {
  const request = http().expectOne((one) => one.method === 'PATCH' && one.url === '/v1/organization');
  request.flush(body as object, {status, statusText: status === 200 ? 'OK' : 'Error'});
  return request.request;
}

describe('SurfacesSection, an admin’s Whom to ask', () => {
  it('titles Whom to ask as a heading of the section, which names its choices', async () => {
    const {element} = await render('manage');
    const heading = [...element.querySelectorAll('h3')].find((one) => visibleText(one) === 'Whom to ask')!;
    expect(heading).toBeDefined();
    const group = element.querySelector('fieldset.whom')!;
    expect(group.getAttribute('aria-labelledby')).toBe(heading.id);
    expect(group.querySelector('legend')).toBeNull();
  });

  it('lists the three surfaces with their state in words, and the commands that switch one from a terminal', async () => {
    const {element} = await render('manage');
    const rows = [...element.querySelectorAll('.surface-row')];
    expect(rows.map((row) => visibleText(row.querySelector('.surface-name')))).toEqual(['Claude connectors', 'ChatGPT app', 'API and SDK tokens']);
    expect(rows.map((row) => visibleText(row.querySelector('.chip')))).toEqual(['On', 'Off', 'On']);
    // No toggle: the console shows them and never switches them (R16.4).
    expect(element.querySelector('.surfaces input[type=checkbox], [role=switch]')).toBeNull();
    const chatgpt = rows[1];
    const button = chatgpt.querySelector<HTMLButtonElement>('button')!;
    expect(visibleText(button)).toBe('Switch from a terminal');
    const pop = element.querySelector<HTMLElement>(`#${button.getAttribute('popovertarget')}`)!;
    expect([...pop.querySelectorAll('bt-command code')].map((code) => code.textContent?.replace(/\s+/g, ' ').trim())).toEqual(['baton login --admin', 'baton org surface chatgpt-app on --reason "…"']);
    expect(visibleText(pop.querySelector('.meta'))).toBe('The reason is kept in Acme’s journal.');
    const claude = element.querySelector<HTMLElement>(`#${rows[0].querySelector('button')!.getAttribute('popovertarget')}`)!;
    expect(claude.querySelectorAll('bt-command code')[1].textContent?.replace(/\s+/g, ' ').trim()).toBe('baton org surface claude-connectors off --reason "…"');
    await expectNoAxeViolations(element);
  });

  it('selects the saved setting, previews what a refused agent says, and shows no save bar until the choice differs', async () => {
    const {element, pick} = await render('manage');
    expect(element.querySelector<HTMLInputElement>('.choice input:checked')?.value).toBe('nobody');
    expect(visibleText(element.querySelector('.preview-title'))).toBe('What a member’s ChatGPT agent is told now');
    expect(visibleText(element.querySelector('.preview blockquote'))).toBe('ChatGPT is turned off for Acme. Ask an admin of Acme; the console lists them.');
    expect(element.querySelector('.savebar')).toBeNull();
    await pick('Acme’s admins, by name');
    expect(visibleText(element.querySelector('.preview blockquote'))).toBe('ChatGPT is turned off for Acme. Ask an admin of Acme to switch it on: Lea Park, Omar Haddad.');
    expect(visibleText(element.querySelector('.opt.is-chosen .warn-line'))).toBe('Their names reach the company that runs each refused agent: OpenAI while the ChatGPT app is off.');
    expect(visibleText(element.querySelector('.savebar .grow'))).toBe('Whom to ask changed: Acme’s admins, by name');
    await pick('The console');
    expect(element.querySelector('.savebar')).toBeNull();
    await expectNoAxeViolations(element);
  });

  it('shows the contact field only while A contact you write is chosen, counts the trimmed text, and ends the preview with one period (AC-450)', async () => {
    const {fixture, element, pick} = await render('manage');
    expect(element.querySelector('#contact-text')).toBeNull();
    await pick('A contact you write');
    const field = element.querySelector<HTMLInputElement>('#contact-text')!;
    expect(field.type).toBe('text');
    expect(field.hasAttribute('maxlength')).toBe(false);
    expect(visibleText(element.querySelector('.preview blockquote'))).toBe('ChatGPT is turned off for Acme. Acme says whom to ask: …');
    expect(visibleText(element.querySelector('.preview .meta'))).toBe('Write the contact to see what the agent is told.');
    await userEvent.type(field, '  the IT service desk.  ');
    await fixture.whenStable();
    expect(visibleText(element.querySelector('.contact-count'))).toBe('20 of 200');
    expect(visibleText(element.querySelector('.preview blockquote'))).toBe('ChatGPT is turned off for Acme. Acme says whom to ask: the IT service desk.');
    expect(element.querySelector('.preview blockquote')?.textContent).not.toContain('desk..');
    expect(visibleText(element.querySelector('.opt.is-chosen .warn-line'))).toBe(
      'This text reaches the company that runs each refused agent: OpenAI while the ChatGPT app is off. Name a team, a desk, a channel or a shared mailbox, not a person.',
    );
    // The text stays when the admin looks at another card and comes back.
    await pick('The console');
    await pick('A contact you write');
    expect(element.querySelector<HTMLInputElement>('#contact-text')!.value).toBe('  the IT service desk.  ');
    await expectNoAxeViolations(element);
  });

  it('refuses an empty contact and one with a hidden character on Save, before the dialog, with focus on the field', async () => {
    const {fixture, element, pick, dialog} = await render('manage');
    await pick('A contact you write');
    const save = () => element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!;
    await userEvent.click(save());
    await fixture.whenStable();
    const field = element.querySelector<HTMLInputElement>('#contact-text')!;
    expect(visibleText(element.querySelector('#contact-text-error'))).toBe('Write whom to ask, or choose another option.');
    expect(field.getAttribute('aria-invalid')).toBe('true');
    expect(field.getAttribute('aria-describedby')).toContain('contact-text-error');
    expect(document.activeElement).toBe(field);
    expect(dialog().open).toBe(false);
    await userEvent.type(field, 'the desk\u202e');
    await userEvent.click(save());
    await fixture.whenStable();
    expect(visibleText(element.querySelector('#contact-text-error'))).toBe('This contact holds a hidden control or direction character, often pasted from a document. Retype it, or paste it as plain text.');
    expect(dialog().open).toBe(false);
    http().expectNone((one) => one.method === 'PATCH');
  });

  it('saves the contact with the reason and the version read; the dialog and the toast say what a refused agent now says (AC-450)', async () => {
    const {fixture, element, pick, dialog} = await render('manage');
    await pick('A contact you write');
    await userEvent.type(element.querySelector<HTMLInputElement>('#contact-text')!, 'the IT service desk.');
    await userEvent.click(element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!);
    await fixture.whenStable();
    expect(dialog().open).toBe(true);
    expect(visibleText(dialog().querySelector('h1'))).toBe('Change whom to ask?');
    expect([...dialog().querySelectorAll('.consequences li')].map((li) => visibleText(li))).toEqual([
      'From now on, a member whose agent is refused is told: “Acme says whom to ask: the IT service desk.”',
      'This text reaches the company that runs each refused agent: OpenAI while the ChatGPT app is off.',
      'Every member of Acme reads it on My agents. Acme’s journal keeps it, with your name and your reason.',
    ]);
    expect(visibleText(dialog().querySelector('label'))).toBe('Why (shown in Acme’s journal)');
    await userEvent.type(dialog().querySelector('textarea')!, 'Send surface requests to the desk');
    await userEvent.click([...dialog().querySelectorAll('button')].find((one) => visibleText(one) === 'Save whom to ask')!);
    const saved = organization({setting: 'text', text: 'the IT service desk.'});
    const request = patched(200, {...saved, version: 4});
    expect(request.body).toEqual({surface_contact: {setting: 'text', text: 'the IT service desk.'}, reason: 'Send surface requests to the desk'});
    expect(request.headers.get('If-Match')).toBe('"3"');
    expect(request.headers.get('Idempotency-Key')).toBeTruthy();
    await settle(fixture);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Whom to ask saved. A refused agent now says: ask the IT service desk.');
    expect(dialog().open).toBe(false);
  });

  it('sends no text for the console or the admins setting, and drops the text written at save', async () => {
    const {fixture, element, pick, dialog} = await render('manage', {org: organization({setting: 'text', text: 'the desk'})});
    await pick('Acme’s admins, by name');
    await userEvent.click(element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!);
    await fixture.whenStable();
    expect([...dialog().querySelectorAll('.consequences li')].map((li) => visibleText(li))[0]).toBe('From now on, a member whose agent is refused is told: “Ask an admin of Acme to switch it on: Lea Park, Omar Haddad.”');
    await userEvent.type(dialog().querySelector('textarea')!, 'Name the admins from now on');
    await userEvent.click([...dialog().querySelectorAll('button')].find((one) => visibleText(one) === 'Save whom to ask')!);
    expect(patched(200, {...organization({setting: 'admins', text: null}), version: 4}).body).toEqual({surface_contact: {setting: 'admins', text: null}, reason: 'Name the admins from now on'});
    await settle(fixture);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Whom to ask saved. A refused agent now names Lea Park and Omar Haddad.');
  });

  it('puts focus on the saved card’s choice once a keyboard save takes the save bar away, never on the page', async () => {
    const {fixture, element, pick, dialog} = await render('manage');
    // The page shows what baton saved, as the Devices page does with the section's saved event.
    fixture.componentInstance.saved.subscribe((saved) => fixture.componentRef.setInput('organization', saved));
    await pick('Acme’s admins, by name');
    element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!.focus();
    await userEvent.keyboard('{Enter}');
    await fixture.whenStable();
    await userEvent.type(dialog().querySelector('textarea')!, 'Name the admins from now on');
    [...dialog().querySelectorAll('button')].find((one) => visibleText(one) === 'Save whom to ask')!.focus();
    await userEvent.keyboard('{Enter}');
    patched(200, {...organization({setting: 'admins', text: null}), version: 4});
    await settle(fixture);
    expect(dialog().open).toBe(false);
    expect(element.querySelector('.savebar')).toBeNull();
    expect(document.activeElement).toBe(element.querySelector('#whom-admins'));
  });

  it('says the console’s own sentence when baton refuses a contact, never its detail, and Edit the contact keeps the reason', async () => {
    const {fixture, element, pick, dialog} = await render('manage');
    await pick('A contact you write');
    await userEvent.type(element.querySelector<HTMLInputElement>('#contact-text')!, 'the desk');
    await userEvent.click(element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!);
    await fixture.whenStable();
    await userEvent.type(dialog().querySelector('textarea')!, 'Send surface requests to the desk');
    await userEvent.click([...dialog().querySelectorAll('button')].find((one) => visibleText(one) === 'Save whom to ask')!);
    patched(422, {
      type: 'https://baton.firefly.dev/problems/validation',
      title: 'Validation failed',
      status: 422,
      detail: 'The contact text is 1 to 200 characters on one line, with no control, hidden or bidirectional character.',
      errors: [{pointer: '/surface_contact/text', detail: 'format'}],
    });
    await settle(fixture);
    const refused = dialog().querySelector('.refused')!;
    expect(visibleText(refused.querySelector('[role=alert]'))).toBe(
      'baton did not save it: the contact must be 1 to 200 characters on one line, with no hidden control or direction character. Whom to ask is still The console.',
    );
    // The console has its own words for this refusal, so no Copy details.
    expect([...refused.querySelectorAll('button')].map((one) => visibleText(one))).toEqual(['Edit the contact']);
    // Focus never falls to the page: it moves to the refusal's one fix, as the alert reads the sentence.
    const edit = [...refused.querySelectorAll<HTMLButtonElement>('button')].find((one) => visibleText(one) === 'Edit the contact')!;
    expect(document.activeElement).toBe(edit);
    await userEvent.click(edit);
    await fixture.whenStable();
    expect(dialog().open).toBe(false);
    expect(document.activeElement).toBe(element.querySelector('#contact-text'));
    await userEvent.click(element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!);
    await fixture.whenStable();
    expect(dialog().querySelector('textarea')!.value).toBe('Send surface requests to the desk');
    expect(dialog().querySelector('.refused')).toBeNull();
  });

  it('says another refusal in the dialog in the console’s words with Copy details, never the server’s detail', async () => {
    const {fixture, element, pick, dialog} = await render('manage');
    await pick('Acme’s admins, by name');
    await userEvent.click(element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!);
    await fixture.whenStable();
    await userEvent.type(dialog().querySelector('textarea')!, 'Name the admins from now on');
    await userEvent.click([...dialog().querySelectorAll('button')].find((one) => visibleText(one) === 'Save whom to ask')!);
    patched(422, {type: 'https://baton.firefly.dev/problems/contact-limit', title: 'Contact limit', status: 422, detail: 'surface_contact rejected by policy rule 7'});
    await settle(fixture);
    expect(dialog().querySelector('.refused')).toBeNull();
    const line = dialog().querySelector('bt-failure-line')!;
    expect(visibleText(line.querySelector('[role=alert]'))).toBe('baton could not do this (contact-limit). Try again; if it keeps failing, copy the details for your admin. Whom to ask did not change.');
    expect(visibleText(dialog())).not.toContain('policy rule 7');
    expect([...line.querySelectorAll('button')].map((one) => visibleText(one))).toEqual(['Copy details']);
    // A refusal Save could get past on a second try keeps focus on Save, never on the page.
    expect(document.activeElement).toBe([...dialog().querySelectorAll('button')].find((one) => visibleText(one) === 'Save whom to ask'));
  });

  it('asks for a fresh sign-in before the save when the last one is older than 15 minutes, keeping the choice and the reason', async () => {
    const {fixture, element, pick, dialog} = await render('manage', {fresh: false});
    await pick('Acme’s admins, by name');
    await userEvent.click(element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!);
    await fixture.whenStable();
    await userEvent.type(dialog().querySelector('textarea')!, 'Name the admins from now on');
    await userEvent.click([...dialog().querySelectorAll('button')].find((one) => visibleText(one) === 'Save whom to ask')!);
    await fixture.whenStable();
    expect(visibleText(dialog().querySelector('.step-up p'))).toBe(
      'baton asks for this before changes that reach every member’s agent. Your last sign-in was at 08:10; this needs one from the last 15 minutes. Your choice and reason are kept, and you come back here.',
    );
    http().expectNone((one) => one.method === 'PATCH');
  });

  it('turns read-only when baton says the reader is no longer an admin', async () => {
    const {fixture, element, pick, dialog} = await render('manage');
    await pick('Acme’s admins, by name');
    await userEvent.click(element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!);
    await fixture.whenStable();
    await userEvent.type(dialog().querySelector('textarea')!, 'Name the admins from now on');
    await userEvent.click([...dialog().querySelectorAll('button')].find((one) => visibleText(one) === 'Save whom to ask')!);
    patched(403, {type: 'https://baton.firefly.dev/problems/forbidden', title: 'Forbidden', status: 403});
    await settle(fixture);
    expect(element.querySelector('bt-reason-dialog')).toBeNull();
    expect(visibleText(element.querySelector('bt-banner'))).toContain('You are no longer an admin of Acme, so whom to ask did not change.');
    expect(element.querySelector('.choice')).toBeNull();
    expect(element.querySelector('.savebar')).toBeNull();
    // No way to change what the reader may no longer change; the admins are named and found in People instead.
    expect([...element.querySelectorAll('a')].map((one) => visibleText(one))).not.toContain('Change whom to ask');
    expect(element.querySelector('.admins a')?.getAttribute('href')).toBe('/org/people?role=admin');
  });

  it('says someone changed it meanwhile, asks the page to read it again, and keeps the admin’s choice', async () => {
    const {fixture, element, pick, dialog} = await render('manage');
    let reloads = 0;
    fixture.componentInstance.reload.subscribe(() => reloads++);
    await pick('Acme’s admins, by name');
    await userEvent.click(element.querySelector<HTMLButtonElement>('.savebar .btn.primary')!);
    await fixture.whenStable();
    await userEvent.type(dialog().querySelector('textarea')!, 'Name the admins from now on');
    await userEvent.click([...dialog().querySelectorAll('button')].find((one) => visibleText(one) === 'Save whom to ask')!);
    patched(412, {type: 'https://baton.firefly.dev/problems/stale-version', title: 'Stale version', status: 412});
    await settle(fixture);
    expect(reloads).toBe(1);
    expect(dialog().open).toBe(false);
    expect(visibleText(element.querySelector('bt-banner'))).toContain('Someone changed this while you were reading. Here is the current setting; your choice is kept below it, so check it and save again.');
    fixture.componentRef.setInput('organization', {...organization({setting: 'text', text: 'the desk'}), version: 4});
    await fixture.whenStable();
    expect(element.querySelector<HTMLInputElement>('.choice input:checked')?.value).toBe('admins');
    expect(visibleText(element.querySelector('.saved-now'))).toBe('Saved now: A contact you write, “the desk”');
  });

  it('names the admins it leaves out when more than 3 would be named (EC-157)', async () => {
    const four = [...admins, person('mbr_cara', 'Cara Lind'), person('mbr_raj', 'Raj Mehta')];
    const {element, pick} = await render('manage', {people: four});
    await pick('Acme’s admins, by name');
    expect(visibleText(element.querySelector('.preview blockquote'))).toBe('ChatGPT is turned off for Acme. Ask an admin of Acme to switch it on: Cara Lind, Lea Park, Omar Haddad.');
    expect(visibleText(element.querySelector('.not-named'))).toBe('Raj Mehta is not named: the agent names the first 3 admins by name.');
  });

  it('says what a refused agent would be told while every surface is on', async () => {
    const {element} = await render('manage', {org: organization({setting: 'nobody', text: null}, {claude_connectors: true, chatgpt_app: true, api_tokens: true})});
    expect(visibleText(element.querySelector('.preview-title'))).toBe('If you turn off the ChatGPT app, a member’s agent is told');
  });
});

describe('SurfacesSection, Surfaces in Acme for every member', () => {
  it('says once that the admins switch the surfaces, in the lead, never again under the list', async () => {
    const {element} = await render('read', {role: 'member'});
    expect(visibleText(element.querySelector('.lead'))).toBe('Which agent apps may reach baton. Acme’s admins switch them.');
    expect(element.querySelector('.only-admins')).toBeNull();
    expect(element.textContent).not.toContain('Only an admin of Acme changes this.');
  });

  it('puts each surface’s state at the row’s end on a phone, never leaving its right half empty', async () => {
    await page.viewport(390, 844);
    try {
      const {element} = await render('read', {role: 'member'});
      for (const row of element.querySelectorAll('.surface-row')) {
        const chip = row.querySelector('.chip')!.getBoundingClientRect();
        const box = row.getBoundingClientRect();
        expect(box.right - chip.right).toBeLessThanOrEqual(parseFloat(getComputedStyle(row).paddingRight) + 1);
      }
    } finally {
      await page.viewport(1440, 900);
    }
  });

  it('shows a member the surfaces, the sentence their agent gives, Acme’s admins and that only an admin changes it (AC-448)', async () => {
    const {element} = await render('read', {role: 'member'});
    expect(visibleText(element.querySelector('h2'))).toBe('Surfaces in Acme');
    expect([...element.querySelectorAll('.surface-row')].map((row) => `${visibleText(row.querySelector('.surface-name'))} ${visibleText(row.querySelector('.chip'))}`)).toEqual([
      'Claude connectors On',
      'ChatGPT app Off',
      'API and SDK tokens On',
    ]);
    expect(visibleText(element.querySelector('blockquote'))).toBe('Ask an admin of Acme; the console lists them.');
    expect(visibleText(element.querySelector('.admins-line'))).toBe('Acme’s admins are Lea Park and Omar Haddad.');
    // The link lands on the admins, not everyone (People's ?role=admin).
    expect(element.querySelector('.admins a')?.getAttribute('href')).toBe('/org/people?role=admin');
    // No control that changes the setting.
    expect(element.querySelector('input, .savebar, button')).toBeNull();
    await expectNoAxeViolations(element);
  });

  it('quotes a contact as it is, with no names line, and gives an admin the way to change it', async () => {
    const {element} = await render('read', {role: 'admin', org: organization({setting: 'text', text: 'the IT service desk.'})});
    expect(visibleText(element.querySelector('blockquote'))).toBe('Acme says whom to ask: the IT service desk.');
    expect(element.querySelector('.admins-line')).toBeNull();
    const change = [...element.querySelectorAll('a')].find((one) => visibleText(one) === 'Change whom to ask')!;
    expect(change.getAttribute('href')).toBe('/org/devices#surfaces');
    expect(element.querySelector('.only-admins')).toBeNull();
  });
});
