import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {userEvent} from 'vitest/browser';
import type {Claim, Handoff, Project, Session} from 'baton-ui';
import {ana, ben, claim, expectNoAxeViolations, holder, session, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me, project} from '../../testing/console-testing';
import {ConsoleSession} from '../core/session';
import {ClaimDetail} from './claim-detail';

const path = (patterns: string[]) => ({kind: 'path' as const, patterns, branches: '**', source: 'github.com/acme/payments'});
const anaApi = claim({id: 'clm_api', resource: path(['src/api/**']), queue_length: 1});
const anaDocs = claim({id: 'clm_docs', mode: 'intent', resource: path(['docs/refunds.md']), queue_length: 0});
const benWaits = claim({id: 'clm_wait', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, holder: holder(ben), resource: path(['src/api/users.py'])});
const handoffTo = (receiver: {id: string; display_name: string}): Handoff =>
  ({
    id: 'hof_refunds',
    sender: {member: ana, agent: null, device: null, session: null, trust: 'device_hook', at: '2026-12-21T09:00:00Z'},
    sender_kind: 'session',
    receiver: {kind: 'member', member: receiver},
    state: 'proposed',
    claims: [anaApi, anaDocs],
    items: [],
    runs: [],
    context: {},
    evidence: [],
    expires_at: {at: '2026-12-22T01:00:00Z', seconds_remaining: 55_000},
    created_at: '2026-12-21T09:00:00Z',
    version: 1,
  }) as Handoff;
const policy = (enforcement: 'advise' | 'enforce') => ({project: 'prj_payments', version: 6, document: {}, effective: {enforcement, exempt_paths: [], shared_paths: []}, overrides: [], created_at: '2026-12-18T09:00:00Z'});

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  for (let round = 0; round < 4; round++) {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(record: Claim, options: {enforcement?: 'advise' | 'enforce'; handoff?: Handoff | null; reader?: 'admin' | 'member'; project?: Project; holderState?: 'active' | 'stale'; holderSession?: Session; asOf?: string; queue?: Claim[]} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  if (options.asOf) await TestBed.inject(Router).navigateByUrl(`/?as_of=${options.asOf}`);
  const signedIn = TestBed.inject(ConsoleSession).load();
  answer('/v1/me', me(options.reader ?? 'admin'));
  await signedIn;
  const fixture = TestBed.createComponent(ClaimDetail);
  fixture.componentRef.setInput('claimId', record.id);
  fixture.componentRef.setInput('project', options.project ?? project('acme/payments', 'Payments'));
  await settle(fixture);
  answer(`/v1/claims/${record.id}`, record);
  await settle(fixture);
  answer(`/v1/claims/${record.id}/queue`, record.queue_length ? (options.queue ?? [benWaits]) : []);
  answer('/v1/sessions/ses_1', options.holderSession ?? session({state: options.holderState ?? 'active'}));
  answer('/v1/projects/prj_payments/policy', policy(options.enforcement ?? 'advise'));
  if (options.handoff) answer('/v1/handoffs/hof_refunds', options.handoff);
  await settle(fixture);
  const element = fixture.nativeElement as HTMLElement;
  const button = (name: string) => [...element.querySelectorAll('button, a')].find((one) => visibleText(one) === name) as HTMLElement | undefined;
  return {fixture, element, button};
}

describe('ClaimDetail', () => {
  afterEach(() => http().match(() => true));

  it('says a carried claim follows the handoff and ends at its expiry, and points the receiver to the inbox', async () => {
    const {element, button} = await render({...anaApi, carried_by: 'hof_refunds'}, {handoff: handoffTo({id: 'mbr_lea', display_name: 'Lea Park'})});
    const facts = visibleText(element.querySelector('.facts'));
    expect(facts).toContain('Until Dec 22, 02:00 (in 15 h) at the latest');
    expect(facts).toContain('In Ana’s handoff to you, sent at 10:00. It follows the handoff, not Ana’s heartbeats: accepting moves it to you; a decline or expiry sends it back to Ana’s session.');
    expect(button('Open the handoff in your inbox')?.getAttribute('href')).toBe('/inbox');
    expect(button('Ask Ana to hand it over')).toBeUndefined();
    await expectNoAxeViolations(element);
  });

  it('tells anyone but the receiver that a carried claim cannot be asked for', async () => {
    const {element, button} = await render({...anaApi, carried_by: 'hof_refunds'}, {handoff: handoffTo({id: 'mbr_ben', display_name: 'Ben Okafor'})});
    expect(visibleText(element.querySelector('.detail-actions .note'))).toBe('It is in Ana’s handoff to Ben Okafor, so it cannot be asked for now.');
    expect(button('Ask Ana to hand it over')).toBeUndefined();
    expect(button('Break claim…')).toBeDefined();
  });

  it('says whose next session a parked claim waits for, and offers its owner Release', async () => {
    const parked = claim({id: 'clm_parked', lease_class: 'parked', holder: holder({id: 'mbr_lea', display_name: 'Lea Park'}, {session: null}), queue_length: 0, parked_from_handoff: null, lease_end: {at: '2026-12-21T17:42:00Z', seconds_remaining: 28_800}});
    const {element} = await render(parked);
    expect(visibleText(element.querySelector('bt-banner'))).toBe('Parked for Lea Park until Lea’s next session in Payments, until 18:42');
    expect(visibleText(element.querySelector('.detail-actions'))).toBe('Release');
  });

  it('offers a quiet Copy details under the sentence when Release fails with an error the console has no sentence for', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => void writes.push(text));
    const parked = claim({id: 'clm_parked', lease_class: 'parked', holder: holder({id: 'mbr_lea', display_name: 'Lea Park'}, {session: null}), queue_length: 0, parked_from_handoff: null});
    const {fixture, element, button} = await render(parked);
    button('Release')!.click();
    await settle(fixture);
    http()
      .expectOne('/v1/claims/clm_parked:release')
      .flush({type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500, instance: 'req-5b0e2d9f7a13c468'}, {status: 500, statusText: 'Internal Server Error'});
    await settle(fixture);
    const actions = element.querySelector('.detail-actions') as HTMLElement;
    const alert = actions.querySelector<HTMLElement>('[role=alert]')!;
    expect(visibleText(alert)).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    const copy = [...actions.querySelectorAll('button')].find((one) => visibleText(one) === 'Copy details')!;
    expect(copy.classList.contains('quiet')).toBe(true);
    expect(alert.contains(copy)).toBe(false);
    copy.click();
    await settle(fixture);
    expect(writes[0]).toMatch(/^type: unavailable\nstatus: 500\ntime: \S+\nrequest: req-5b0e2d9f7a13c468$/);
    await expectNoAxeViolations(actions);
  });

  it('offers Copy details in the break dialog when the break fails with an error the console has no sentence for', async () => {
    const {fixture, element, button} = await render(anaApi, {holderState: 'stale'});
    button('Break claim…')!.click();
    await settle(fixture);
    const dialog = element.querySelector('dialog') as HTMLDialogElement;
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out today and Ben needs it');
    await settle(fixture);
    (dialog.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle(fixture);
    http()
      .expectOne('/v1/claims/clm_api:break')
      .flush({type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500, instance: 'req-5b0e2d9f7a13c468'}, {status: 500, statusText: 'Internal Server Error'});
    await settle(fixture);
    expect(visibleText(dialog.querySelector('[role=alert]'))).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    expect([...dialog.querySelectorAll('button')].map((one) => visibleText(one))).toEqual(['Copy details', 'Keep claim', 'Break claim']);
  });

  it('says what an empty 404 or 412 to a break means, not that baton could not break the claim', async () => {
    const {fixture, element, button} = await render(anaApi, {holderState: 'stale'});
    button('Break claim…')!.click();
    await settle(fixture);
    const dialog = element.querySelector('dialog') as HTMLDialogElement;
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out today and Ben needs it');
    await settle(fixture);
    const breakAnswered = async (status: number, statusText: string) => {
      (dialog.querySelector('button[type=submit]') as HTMLButtonElement).click();
      await settle(fixture);
      http().expectOne('/v1/claims/clm_api:break').flush(null, {status, statusText});
      await settle(fixture);
      return visibleText(dialog.querySelector('[role=alert]'));
    };
    expect(await breakAnswered(404, 'Not Found')).toBe('This no longer exists, or you cannot see it.');
    expect(await breakAnswered(412, 'Precondition Failed')).toBe('Someone changed this while you were reading. Reload the page to see the current version.');
  });

  it('lists what a break does in an advise project: the token, the files, the waiter’s own request, the handoff', async () => {
    const {fixture, element, button} = await render({...anaApi, carried_by: 'hof_refunds'}, {handoff: handoffTo({id: 'mbr_lea', display_name: 'Lea Park'})});
    button('Break claim…')!.click();
    await settle(fixture);
    const dialog = element.querySelector('dialog') as HTMLDialogElement;
    expect(dialog.open).toBe(true);
    expect([...dialog.querySelectorAll('.consequences li')].map((line) => visibleText(line))).toEqual([
      'Ana’s fencing token 70 stops working at once. Payments warns on conflicts (advise), so Ana’s next edit there gets a warning.',
      'Ana’s files are not changed; only the claim ends.',
      'Ben Okafor, 1st of 1 waiting, gets src/api/users.py right away.',
      'It leaves Ana’s handoff to you, which then carries only docs/refunds.md.',
      'Ana is told in the inbox and at the session’s next call, with your reason.',
    ]);
    expect(visibleText(dialog.querySelector('.dlg .warn'))).toBe('Ana’s session is active now (last seen 9 s ago). Ana may be editing these files.');
  });

  it('names the sections of one document once, under it, in what the handoff carries after a break', async () => {
    const section = (title: string) => claim({id: title, resource: {kind: 'doc_part', document: 'EU fee report.docx', part: {scheme: 'heading', path: [title]}, branches: '**'}});
    const handoff = {...handoffTo({id: 'mbr_lea', display_name: 'Lea Park'}), claims: [anaApi, section('2 Market size'), section('3 Fees by country')]};
    const {fixture, element, button} = await render({...anaApi, carried_by: 'hof_refunds'}, {handoff});
    button('Break claim…')!.click();
    await settle(fixture);
    const lines = [...element.querySelectorAll('dialog .consequences li')].map((line) => visibleText(line));
    expect(lines).toContain('It leaves Ana’s handoff to you, which then carries only 2 Market size and 3 Fees by country in EU fee report.docx.');
  });

  it('names a section, then its document, in its sentences, while its queue row keeps the document first', async () => {
    const resource: Claim['resource'] = {kind: 'doc_part', document: 'EU fee report.docx', part: {scheme: 'heading', path: ['3 Fees by country']}, branches: '**'};
    const section = claim({id: 'clm_fees', enforcement: 'advisory', resource, queue_length: 1});
    const waits = claim({id: 'clm_w_fees', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, holder: holder(ben), resource});
    const {fixture, element, button} = await render(section, {queue: [waits]});
    expect(visibleText(element.querySelector('.queue li .muted'))).toBe('· Exclusive on EU fee report.docx › 3 Fees by country');
    button('Ask Ana to hand it over')!.click();
    await settle(fixture);
    expect((element.querySelector('#ask-text') as HTMLTextAreaElement).value).toBe('Could you hand 3 Fees by country in EU fee report.docx to me when you reach a stopping point?');
    button('Cancel')!.click();
    await settle(fixture);
    button('Break claim…')!.click();
    await settle(fixture);
    const dialog = element.querySelector('dialog') as HTMLDialogElement;
    expect(visibleText(dialog.querySelector('h1'))).toBe('Break Ana Ruiz’s claim on 3 Fees by country in EU fee report.docx?');
    expect([...dialog.querySelectorAll('.consequences li')].map((line) => visibleText(line))).toContain('Ben Okafor, 1st of 1 waiting, gets 3 Fees by country in EU fee report.docx right away.');
  });

  it('lists a repository path’s fencing token among its facts, and joins Until to its hold with no space before the comma', async () => {
    const {element} = await render(anaApi);
    const facts = [...element.querySelectorAll('.facts dt')].map((term) => [visibleText(term), (term.nextElementSibling as HTMLElement).textContent!.replace(/\s+/g, ' ').trim()]);
    expect(facts).toContainEqual(['Fencing token', '70 · renews with heartbeats']);
    expect(facts.find(([term]) => term === 'Until')![1]).toMatch(/^10:52 \(in 9 min\), held at most until 17:58$/);
    expect(element.querySelector('details.for-agents')).toBeNull();
  });

  it('keeps a writer’s section in her words: Until lasts while her agent works on it, and the token waits under For agents', async () => {
    const cowork = {id: 'agt_lea_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'};
    const section = claim({
      id: 'clm_fees',
      lease_class: 'connector',
      holder: holder(ana, {agent: cowork, device: {id: 'dev_claude', name: 'Claude', kind: 'connector'}}),
      resource: {kind: 'doc_part', document: 'EU fee report.docx', uri: 'https://acme.sharepoint.com/sites/pricing/EU fee report.docx', part: {scheme: 'heading', path: ['3 Fees by country'], label: '3 Fees by country'}, branches: '**'},
      queue_length: 1,
    });
    const {element} = await render(section, {holderSession: session({state: 'active', agent: cowork, host_kind: 'mcp:claude-ai', device: {id: 'dev_claude', name: 'Claude', kind: 'connector'}})});
    const facts = (root: Element) => [...root.querySelectorAll(':scope > dt')].map((term) => [visibleText(term), (term.nextElementSibling as HTMLElement).textContent!.replace(/\s+/g, ' ').trim()]);
    const main = facts(element.querySelector('.facts')!);
    expect(main.map(([term]) => term)).toEqual(['Since', 'Until']);
    expect(main[1][1]).toBe('10:52 (in 9 min), longer while Claude Cowork keeps working on it');
    const agents = element.querySelector('details.for-agents') as HTMLDetailsElement;
    expect(agents.open).toBe(false);
    expect(visibleText(agents.querySelector('summary'))).toBe('For agents');
    expect(facts(agents.querySelector('dl')!)).toEqual([
      ['Fencing token', '70'],
      ['Held at most until', '17:58'],
    ]);
    // Who waits reads the part in words too, never in code type.
    expect(element.querySelector('.queue li')).not.toBeNull();
    expect(element.querySelector('.queue code')).toBeNull();
    await expectNoAxeViolations(element);
  });

  it('names a stale holder working in a terminal herself by her session, never as an agent (host_kind direct, D726)', async () => {
    const mbp = {id: 'dev_1', name: 'ana-mbp', kind: 'local' as const};
    const terminal = session({state: 'stale', agent: {id: 'agt_ana_direct', host_kind: 'direct', label: '', device: mbp}, host_kind: 'direct', device: mbp});
    const {element} = await render(anaApi, {holderState: 'stale', holderSession: terminal});
    expect(visibleText(element.querySelector('bt-banner .banner[data-tone=warning] .body'))).toBe('Ana Ruiz’s session in a terminal on ana-mbp was last seen at 10:41. The claim lapses by itself at 10:52, in 9 min.');
  });

  it('leads a stale holder’s sheet with a warning: when its session was last seen and when the claim lapses by itself', async () => {
    const {element} = await render(anaApi, {holderState: 'stale'});
    const banner = element.querySelector('bt-banner .banner[data-tone=warning]') as HTMLElement;
    expect(banner).not.toBeNull();
    expect(visibleText(banner.querySelector('.heading'))).toBe('Its session stopped sending heartbeats');
    expect(visibleText(banner.querySelector('.body'))).toBe('Ana Ruiz’s Claude Code on ana-mbp was last seen at 10:41. The claim lapses by itself at 10:52, in 9 min.');
    // Above Held by, so the reader knows the session stopped before reading who holds it.
    const who = element.querySelector('.who')!.getBoundingClientRect();
    expect(banner.compareDocumentPosition(element.querySelector('.who')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // One gap between the groups of the sheet: the banner sits one row gap above Held by, like every other group.
    expect(who.top - banner.getBoundingClientRect().bottom).toBe(parseFloat(getComputedStyle(element).rowGap));
    await expectNoAxeViolations(element);
    TestBed.resetTestingModule();
    const active = await render(anaApi, {holderState: 'active'});
    expect(active.element.querySelector('bt-banner .banner[data-tone=warning]')).toBeNull();
  });

  it('says a stale chat or Cowork holder’s session stopped calling baton: it renews by its calls, not by heartbeats (ADR 0040)', async () => {
    const cowork = {id: 'agt_ana_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'};
    const connector = {id: 'dev_claude', name: 'Claude', kind: 'connector' as const};
    const heading = (element: HTMLElement) => visibleText(element.querySelector('bt-banner .banner[data-tone=warning] .heading'));
    const stale = session({state: 'stale', agent: cowork, host_kind: 'mcp:claude-ai', device: connector, liveness: 'calls'});
    // A claim on a connector lease, its device not a connector.
    const cloud = {id: 'dev_cloud', name: 'claude.ai', kind: 'cloud' as const};
    const byLease = await render({...anaApi, lease_class: 'connector', holder: holder(ana, {agent: cowork, device: cloud})}, {holderSession: {...stale, device: cloud}});
    expect(heading(byLease.element)).toBe('Its session stopped calling baton');
    TestBed.resetTestingModule();
    // A holder on the connector device, whatever its claim's lease.
    const byDevice = await render({...anaApi, holder: holder(ana, {agent: cowork, device: connector})}, {holderSession: stale});
    expect(heading(byDevice.element)).toBe('Its session stopped calling baton');
  });

  it('keeps the stale warning off a carried claim, which follows the handoff, not the heartbeats', async () => {
    const {element} = await render({...anaApi, carried_by: 'hof_refunds'}, {holderState: 'stale', handoff: handoffTo({id: 'mbr_lea', display_name: 'Lea Park'})});
    expect(element.querySelector('bt-banner .banner[data-tone=warning]')).toBeNull();
  });

  it('uses the enforce line in an enforce project, and the stale line for a stale holder', async () => {
    const {fixture, element, button} = await render(anaApi, {enforcement: 'enforce', holderState: 'stale'});
    button('Break claim…')!.click();
    await settle(fixture);
    const dialog = element.querySelector('dialog') as HTMLDialogElement;
    expect(visibleText(dialog.querySelector('.consequences li'))).toBe('Ana’s fencing token 70 stops working at once; Ana’s next edit there is refused.');
    expect(visibleText(dialog.querySelector('.dlg .warn'))).toBe('Ana’s session is stale (no heartbeat for 9 s).');
    expect(dialog.querySelector('input[type=checkbox]')).toBeNull();
  });

  it('says in the Break dialog that a stale chat holder’s session stopped calling baton, with no heartbeat to count', async () => {
    const cowork = {id: 'agt_ana_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'};
    const connector = {id: 'dev_claude', name: 'Claude', kind: 'connector' as const};
    const stale = session({state: 'stale', agent: cowork, host_kind: 'mcp:claude-ai', device: connector, liveness: 'calls'});
    const {fixture, element, button} = await render({...anaApi, lease_class: 'connector', holder: holder(ana, {agent: cowork, device: connector})}, {holderSession: stale});
    button('Break claim…')!.click();
    await settle(fixture);
    expect(visibleText(element.querySelector('dialog .dlg .warn'))).toBe('Ana’s session stopped calling baton.');
  });

  it('says how the claim ended when it ended before the break, and nothing was broken', async () => {
    const {fixture, element, button} = await render(anaApi, {holderState: 'stale'});
    button('Break claim…')!.click();
    await settle(fixture);
    const dialog = element.querySelector('dialog') as HTMLDialogElement;
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out today and Ben needs it');
    await settle(fixture);
    (dialog.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle(fixture);
    const request = http().expectOne('/v1/claims/clm_api:break');
    expect(request.request.headers.get('X-Baton-CSRF')).toBe('csrf-test');
    expect(request.request.headers.get('Idempotency-Key')).toBeTruthy();
    expect(request.request.body).toEqual({reason: 'Ana is out today and Ben needs it', confirm_active: false});
    request.flush({type: 'https://baton.firefly.dev/problems/claim-no-longer-held', title: 'gone', status: 409}, {status: 409, statusText: 'Conflict'});
    await settle(fixture);
    answer('/v1/claims/clm_api', {...anaApi, state: 'released', ended_at: '2026-12-21T09:44:00Z'});
    await settle(fixture);
    expect(visibleText(dialog.querySelector('[role=alert]'))).toBe('This claim ended before you broke it: Ana released it at 10:44. Nothing was broken.');
  });

  it('shows the box, focused, when the holder’s session became active', async () => {
    const {fixture, element, button} = await render(anaApi, {holderState: 'stale'});
    button('Break claim…')!.click();
    await settle(fixture);
    const dialog = element.querySelector('dialog') as HTMLDialogElement;
    await userEvent.type(dialog.querySelector('textarea')!, 'Ana is out today and Ben needs it');
    await settle(fixture);
    (dialog.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle(fixture);
    http()
      .expectOne('/v1/claims/clm_api:break')
      .flush({type: 'https://baton.firefly.dev/problems/confirmation-required', title: 'confirm', status: 409, holder: holder(ana)}, {status: 409, statusText: 'Conflict'});
    await settle(fixture);
    const box = dialog.querySelector('input[type=checkbox]') as HTMLInputElement;
    expect(box).not.toBeNull();
    expect(document.activeElement).toBe(box);
    expect(visibleText(dialog.querySelector('[role=alert]'))).toBe('Ana’s session became active. Check the box to break it anyway.');
  });

  it('tells a reader who may not break claims who can', async () => {
    const {element, button} = await render(anaApi, {reader: 'member', project: project('acme/payments', 'Payments', {your_role: 'contributor'})});
    expect(button('Break claim…')).toBeUndefined();
    expect(visibleText(element.querySelector('.detail-actions .note'))).toBe('Only maintainers of Payments and admins can break claims.');
  });

  // AC-235 (in part: Live's moment and sessions): a claim's sheet at a past moment offers no break and no other action.
  it('offers no action while a past moment is shown, and links on with the moment kept', async () => {
    const {element, button} = await render({...anaApi, state: 'released', ended_at: '2026-12-20T15:00:00Z'}, {asOf: '2026-12-20T16:00:00Z'});
    expect(button('Trace it')?.getAttribute('href')).toBe('/projects/acme/payments/history?from=claim:clm_api&as_of=2026-12-20T16:00:00.000Z');
    TestBed.resetTestingModule();
    const live = await render(anaApi, {asOf: '2026-12-20T16:00:00Z'});
    expect(live.button('Break claim…')).toBeUndefined();
    expect(live.button('Ask Ana to hand it over')).toBeUndefined();
    expect(live.button('Release')).toBeUndefined();
    expect(live.element.querySelector('.detail-actions .actions')).toBeNull();
    expect(element).toBeTruthy();
  });
});
