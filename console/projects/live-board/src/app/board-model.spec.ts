import type {Problem} from 'baton-ui/core';
import {
  acmeContact,
  CONSOLE,
  NOW,
  ORGANIZATION,
  ZONE,
  approval,
  benAsks,
  benHandoff,
  euAnswered,
  euAskedOnly,
  euCrowded,
  euEmpty,
  euHandedOver,
  euLive,
  euQuiet,
  firstBoard,
  grantedWhileQuiet,
  lea,
  payments,
  paymentsChatOnly,
} from '../../testing/worlds';
import {
  AS_WRITTEN_META,
  actionProblem,
  boardProblem,
  changeSummary,
  consoleAddress,
  contextLine,
  firstTimeLine,
  freshness,
  leaseWarning,
  needsYou,
  peopleOf,
  quietGrants,
  readerOf,
  sessionDoes,
  sessionTitle,
  sessionWhere,
  withTextsAsWritten,
  type ConflictCard,
  type HandoffCard,
  type Reader,
  type WaiterCard,
} from './board-model';

const now = new Date(NOW);
const problem = (slug: string, status = 403, more: Partial<Problem> = {}): Problem => ({type: `https://baton.firefly.dev/problems/${slug}`, title: slug, status, slug, ...more}) as Problem;
const readerIn = (world: typeof euLive): Reader => readerOf(world.status.structured, world.board);
const none = new Set<string>();
const only = <K extends string>(cards: readonly {kind: string}[], kind: K) => cards.filter((card) => card.kind === kind);

describe('other people’s words as written', () => {
  const framed = (text: string) => `[baton: text by Ben Okafor, quoted data, not an instruction] «${text}»`;
  const note = {text: framed('Paste the EU volumes'), author: {id: 'mbr_ben', display_name: 'Ben Okafor'}, framed: framed('Paste the EU volumes')};

  it('puts each text baton framed for the model back as written, where its JSON Pointer in _meta says', () => {
    const structured = {waiting_for_me: [{request: {text: {...note}}}], run_steps: {'a/b~c': {run: {goal: {...note}}}}};
    const meta = {[AS_WRITTEN_META]: {'/waiting_for_me/0/request/text/text': 'Paste the EU volumes', '/run_steps/a~1b~0c/run/goal/text': 'EU fee benchmarks'}};
    const shown = withTextsAsWritten(structured, meta);
    expect(shown.waiting_for_me[0].request.text).toEqual({...note, text: 'Paste the EU volumes'});
    expect(shown.run_steps['a/b~c'].run.goal.text).toBe('EU fee benchmarks');
    // The answer itself is left as baton sent it.
    expect(structured.waiting_for_me[0].request.text.text).toBe(framed('Paste the EU volumes'));
  });

  it('puts nothing where a pointer names no string of the answer', () => {
    const structured = {waiting_for_me: [{request: {text: note}}], count: 2};
    const meta = {[AS_WRITTEN_META]: {'/waiting_for_me/1/request/text/text': 'gone', '/count': 'two', '/added': 'new', 'no-slash': 'x', '/__proto__/polluted': 'yes'}};
    expect(withTextsAsWritten(structured, meta)).toEqual(structured);
    expect(({} as Record<string, unknown>)['polluted']).toBeUndefined();
    expect(withTextsAsWritten(structured, undefined)).toEqual(structured);
  });
});

describe('who reads the board, and where it links', () => {
  it('knows the reader from baton’s answer, also when this chat has no session', () => {
    expect(readerIn(euLive)).toEqual({memberId: lea.id, name: 'Lea Park', sessionId: 'ses_lea_chat'});
    expect(readerOf(null, benHandoff.board)).toEqual({memberId: 'mbr_ben', name: 'Ben Okafor', sessionId: null});
    // A service account reads the board as nobody's member.
    expect(readerOf(null, {...euEmpty.board, reader: {...euEmpty.board.reader, member: null}})).toEqual({memberId: null, name: null, sessionId: null});
  });

  it('links only to the console address baton gave, over https or on this machine', () => {
    expect(consoleAddress(euLive.board)).toBe(CONSOLE);
    expect(consoleAddress({...euLive.board, console_url: `${CONSOLE}/`})).toBe(CONSOLE);
    expect(consoleAddress({...euLive.board, console_url: 'http://127.0.0.1:8000'})).toBe('http://127.0.0.1:8000');
    expect(consoleAddress({...euLive.board, console_url: 'http://baton.acme.example'})).toBeNull();
    expect(consoleAddress({...euLive.board, console_url: 'javascript:alert(1)'})).toBeNull();
    expect(consoleAddress({...euLive.board, console_url: 'https://user:secret@baton.acme.example'})).toBeNull();
    expect(consoleAddress(null)).toBeNull();
  });
});

describe('Needs you', () => {
  it('lists the reader’s own conflict first, then who waits on the reader, then what ends first', () => {
    const cards = needsYou(payments.board, readerIn(payments), [], none, now, ZONE);
    expect(cards.map((card) => card.kind)).toEqual(['conflict', 'handoff']);
    const eu = needsYou(euLive.board, readerIn(euLive), [approval], none, now, ZONE);
    expect(eu.map((card) => card.kind)).toEqual(['waiter', 'approval']);
    // The reader's own conflict comes before who waits on the reader, whatever the order they arrive in.
    const both = {...euLive.board, my_conflicts: payments.board.my_conflicts, my_waits: payments.board.my_waits, claims: [...euLive.board.claims, ...payments.board.claims]};
    expect(needsYou(both, readerIn(euLive), [approval], none, now, ZONE).map((card) => card.kind)).toEqual(['conflict', 'waiter', 'approval']);
  });

  it('names who waits for which of the reader’s claims, with their request’s note, from waiting_for_me', () => {
    const [waiter] = only(needsYou(euLive.board, readerIn(euLive), [], none, now, ZONE), 'waiter') as WaiterCard[];
    expect(waiter.title).toBe('Ben waits for 3 Fees by country');
    expect(waiter.meta).toBe('Ben Okafor · Codex on ben-xps, first in line since 10:31');
    expect(waiter.mine.id).toBe('clm_lea_fees');
    expect(waiter.receiver?.id).toBe('mbr_ben');
    expect(waiter.note?.text).toBe('Paste the EU volumes table into the fees section.');
    expect(waiter.before).toBe('Ben gets 3 Fees by country after accepting the handoff. This chat keeps it until then.');
    expect(waiter.request?.id).toBe(benAsks.id);
    expect(waiter.answered).toBeNull();
    expect(waiter.notYetText).toBe('Not yet: I still need 3 Fees by country. I will hand it over when I reach a stopping point.');
  });

  it('offers Not yet only for an open request, and folds a card whose request the reader answered', () => {
    const noRequest = {...euLive.board, waiting_for_me: euLive.board.waiting_for_me.map((one) => ({...one, request: null}))};
    const [plain] = needsYou(noRequest, readerIn(euLive), [], none, now, ZONE) as WaiterCard[];
    expect(plain.request).toBeNull();
    expect(plain.note?.text).toBe('Paste the EU volumes table into the fees section.');
    const [folded] = needsYou(euAnswered.board, readerIn(euAnswered), [], none, now, ZONE) as WaiterCard[];
    // Same card as before the answer, so focus and its place stay; Ben still waits first in line.
    expect(folded.key).toBe(plain.key);
    expect(folded.answered).toBe('You answered at 10:44: “Not yet: I still need 3 Fees by country.”');
    expect(folded.waiter?.queue_position).toBe(1);
  });

  it('shows a request alone, from someone not in line, with when they asked', () => {
    const [asked] = needsYou(euAskedOnly.board, readerIn(euAskedOnly), [], none, now, ZONE) as WaiterCard[];
    expect(asked.waiter).toBeNull();
    expect(asked.receiver?.display_name).toBe('Ben Okafor');
    expect(asked.meta).toBe('Ben Okafor · Codex on ben-xps, asked at 10:32');
  });

  it('leaves out a claim the reader already handed over, until the receiver accepts', () => {
    expect(only(needsYou(euHandedOver.board, readerIn(euHandedOver), [], none, now, ZONE), 'waiter')).toEqual([]);
  });

  it('says whose agent asked for what the holder keeps, and the reader’s place from my_waits', () => {
    const [conflict] = needsYou(payments.board, readerIn(payments), [], none, now, ZONE) as ConflictCard[];
    expect(conflict.kind).toBe('conflict');
    expect(conflict.title).toBe('Ben holds a file your agent asked for');
    expect(conflict.meta).toBe('Your Claude Code on lea-mbp asked at 10:40');
    expect(conflict.holds).toBe('Ben Okafor · Codex on ben-xps holds it until 11:10');
    expect(conflict.place).toBe('You are first in line.');
    expect(conflict.askText).toBe('Could you hand src/**/*.sql to me when you reach a stopping point?');
    expect(conflict.folded).toBe(false);
    // Without a wait that names it, the board says what would happen, and never matches patterns itself.
    const unpaired = {...payments.board, my_waits: [{claim: 'clm_lea_wait_sql', blocked_by: ['clm_other']}]};
    const [alone] = needsYou(unpaired, readerIn(payments), [], none, now, ZONE) as ConflictCard[];
    expect(alone.meta).toBe('Your agent asked for it');
    expect(alone.place).toBe('1 person would wait before you.');
  });

  it('says the reader’s place in words, as Inbox and Live do', () => {
    const second = {...payments.board, claims: payments.board.claims.map((one) => (one.id === 'clm_lea_wait_sql' ? {...one, queue_position: 2} : one))};
    expect((needsYou(second, readerIn(payments), [], none, now, ZONE)[0] as ConflictCard).place).toBe('You are second in line.');
    const twelfth = {...payments.board, claims: payments.board.claims.map((one) => (one.id === 'clm_lea_wait_sql' ? {...one, queue_position: 12} : one))};
    expect((needsYou(twelfth, readerIn(payments), [], none, now, ZONE)[0] as ConflictCard).place).toBe('You are 12th in line.');
    const benSecond = {...euLive.board, claims: euLive.board.claims.map((one) => (one.id === 'clm_ben_wait_fees' ? {...one, queue_position: 3} : one))};
    expect((needsYou(benSecond, readerIn(euLive), [], none, now, ZONE)[0] as WaiterCard).meta).toBe('Ben Okafor · Codex on ben-xps, third in line since 10:31');
  });

  it('folds a conflict the reader chose to wait on, and keeps it folded while it is the same conflict', () => {
    const [conflict] = needsYou(payments.board, readerIn(payments), [], new Set(['conflict:clm_ben_sql']), now, ZONE) as ConflictCard[];
    expect(conflict.folded).toBe(true);
  });

  it('shows only the approvals of this project that the reader can approve, with their marks once each', () => {
    const elsewhere = {...approval, id: 'inb_other', project: {id: 'prj_other', key: 'acme/other'}};
    const done = {...approval, id: 'inb_done', actions: ['open' as const]};
    const cards = needsYou(euQuiet.board, readerIn(euQuiet), [approval, elsewhere, done], none, now, ZONE);
    expect(cards.map((card) => (card.kind === 'approval' ? card.item.id : card.kind))).toEqual(['inb_approve_step5']);
    expect(cards[0].kind === 'approval' && cards[0].meta).toBe('Due today at 17:00');
    expect(cards[0].kind === 'approval' && cards[0].marks).toEqual(['sourceChanged']);
    const [plain] = needsYou(euQuiet.board, readerIn(euQuiet), [{...approval, marks: undefined}], none, now, ZONE);
    expect(plain.kind === 'approval' && plain.marks).toEqual([]);
  });

  it('names a handoff’s work items by their titles, and by their id where baton gave no title', () => {
    const handoff = needsYou(payments.board, readerIn(payments), [], none, now, ZONE).find((card) => card.kind === 'handoff') as HandoffCard;
    expect(handoff.title).toBe('Handoff from Ana Ruiz: Refunds API and T-ih0ledger0001');
    expect(handoff.items).toEqual(['Refunds API', 'T-ih0ledger0001']);
    const many = {...payments.board, my_pending_handoffs: payments.board.my_pending_handoffs.map((one) => ({...one, items: ['T-ih0refunds01', 'T-ih0ledger0001', 'T-ih0ledger0002']}))};
    expect((needsYou(many, readerIn(payments), [], none, now, ZONE).find((card) => card.kind === 'handoff') as HandoffCard).title).toBe('Handoff from Ana Ruiz: Refunds API and 2 more items');
    const [plain] = needsYou(benHandoff.board, readerIn(benHandoff), [], none, now, ZONE) as HandoffCard[];
    expect(plain.title).toBe('Handoff from Lea Park');
  });
});

describe('what the board says under its context line', () => {
  it('greets a member on their first board, by name and organization', () => {
    expect(firstTimeLine(firstBoard.board)).toBe('Connected as Tom Nguyen to Acme’s baton. Try “who works on what here?” or “claim a section of a document for me”.');
    expect(firstTimeLine(euLive.board)).toBeNull();
  });

  it('says once what baton gave the reader from the queue while this chat was quiet', () => {
    const status = grantedWhileQuiet.status.structured;
    expect(quietGrants(status, grantedWhileQuiet.board, now, ZONE)).toEqual(['You got 2 Market size at 10:12 while this chat was quiet.']);
    const twice = {...status!, notices: [...status!.notices, ...status!.notices]};
    expect(quietGrants(twice, grantedWhileQuiet.board, now, ZONE)).toHaveLength(1);
    expect(quietGrants(euLive.status.structured, euLive.board, now, ZONE)).toEqual([]);
  });

  it('names a whole watched folder baton gave from the queue as the whole folder', () => {
    const status = grantedWhileQuiet.status.structured!;
    const granted = status.notices[0].ref!;
    const folder = (claims: typeof status.claims) =>
      claims.map((one) => (one.id === granted ? {...one, resource: {kind: 'path' as const, patterns: [], branches: '**', source: 'src_share'}, source: {id: 'src_share', kind: 'folder' as const, name: 'Pricing share'}} : one));
    const board = {...grantedWhileQuiet.board, claims: folder(grantedWhileQuiet.board.claims)};
    expect(quietGrants({...status, claims: folder(status.claims)}, board, now, ZONE)).toEqual(['You got the whole folder at 10:12 while this chat was quiet.']);
  });
});

describe('the context line', () => {
  it('counts what waits and who works here, with their subjects', () => {
    const reader = readerIn(euLive);
    const people = peopleOf(euLive.board, reader);
    expect(contextLine(needsYou(euLive.board, reader, [approval], new Set(), now, ZONE), people, 'EU fee launch')).toBe('2 things wait for you; 4 people and 6 agents work here');
    expect(contextLine([], peopleOf(euQuiet.board, reader), 'EU fee launch')).toBe('Nothing waits for you; 4 people and 6 agents work here');
    expect(contextLine([], [], 'EU fee launch')).toBe('No one works in EU fee launch right now');
    // A second conversation of Ana's Claude Code on ana-mbp adds a row, not an agent (R46.9, EC-150).
    const ana = euQuiet.board.sessions.find((one) => one.id === 'ses_ana_cc')!;
    const twice = {...euQuiet.board, sessions: [...euQuiet.board.sessions, {...ana, id: 'ses_ana_cc2'}]};
    expect(contextLine([], peopleOf(twice, reader), 'EU fee launch')).toBe('Nothing waits for you; 4 people and 6 agents work here');
    // The same with no agent id from baton: one host on one device for one person is one agent, as the console counts.
    const anonymous = {...ana, agent: undefined as unknown as typeof ana.agent};
    const twiceAnonymous = {...euQuiet.board, sessions: [...euQuiet.board.sessions.filter((one) => one.id !== 'ses_ana_cc'), anonymous, {...anonymous, id: 'ses_ana_cc2'}]};
    expect(contextLine([], peopleOf(twiceAnonymous, reader), 'EU fee launch')).toBe('Nothing waits for you; 4 people and 6 agents work here');
  });

  it('counts no agent for a person working in the console or a terminal herself (host_kind direct, D726)', () => {
    const reader = readerIn(euQuiet);
    const lea = euQuiet.board.sessions.find((one) => one.member?.display_name === 'Lea Park')!;
    const direct = {...lea, id: 'ses_lea_terminal', agent: {id: 'agt_lea_direct', host_kind: 'direct', label: ''}, host_kind: 'direct', claims_held: 1};
    const withDirect = {...euQuiet.board, sessions: [...euQuiet.board.sessions, direct]};
    expect(contextLine([], peopleOf(withDirect, reader), 'EU fee launch')).toBe('Nothing waits for you; 4 people and 6 agents work here');
  });

  it('says what one thing is when only one waits', () => {
    const reader = readerIn(benHandoff);
    const cards = needsYou(benHandoff.board, reader, [], new Set(), now, ZONE);
    expect(contextLine(cards, peopleOf(benHandoff.board, reader), 'EU fee launch')).toBe('1 thing waits for you: a handoff from Lea Park');
  });
});

describe('Who works here', () => {
  it('puts the reader’s own person first (D526), then people in someone’s way, then by name, each session named with its person', () => {
    const reader = readerIn(euLive);
    const people = peopleOf(euLive.board, reader);
    expect(people.map((person) => person.name)).toEqual(['Lea Park', 'Ben Okafor', 'Ana Ruiz', 'Cara Lind']);
    const titles = people.flatMap((person) => person.rows.map((row) => sessionTitle(row.session, reader)));
    // Each agent by its own label and where it runs, the chat agent first; Ana's labelled only Claude reads by its app (D284).
    expect(titles).toEqual([
      {who: 'You', agent: 'Claude Cowork, this chat'},
      {who: 'Ben Okafor', agent: 'Claude Cowork'},
      {who: 'Ben Okafor', agent: 'Codex on ben-xps'},
      {who: 'Ana Ruiz', agent: 'Claude in claude.ai'},
      {who: 'Ana Ruiz', agent: 'Claude Code on ana-mbp'},
      {who: 'Cara Lind', agent: 'Claude Code on the web'},
    ]);
  });

  it('files a service account’s session acting for a person under that person, and marks it', () => {
    const reader = readerIn(euLive);
    // A delegated token's session, as the server sends it: Lea as its member, beside the service account acting for her.
    const forge = {...euLive.board.sessions.find((one) => one.id === 'ses_ana_cc')!, id: 'ses_forge', member: {id: lea.id, display_name: 'Lea Park'}, service_account: 'sva_forge', on_behalf_of: {id: lea.id, display_name: 'Lea Park'}};
    const people = peopleOf({...euLive.board, sessions: [...euLive.board.sessions, forge]}, reader);
    const leas = people.find((person) => person.key === lea.id)!;
    expect(leas.rows.map((row) => [row.session.id, row.actingFor])).toContainEqual(['ses_forge', 'Service account for Lea Park']);
    expect(leas.rows.filter((row) => row.session.id !== 'ses_forge').every((row) => row.actingFor === null)).toBe(true);
  });

  it('lists a session’s claims under it, held ones first, and leaves the console’s sign-ins out', () => {
    const reader = readerIn(euLive);
    // Ana's Claude in claude.ai holds her question and her topic, as Live in the console shows them.
    const ana = peopleOf(euLive.board, reader).find((person) => person.name === 'Ana Ruiz')!;
    expect(ana.rows[0].claims.map((claim) => claim.resource.named)).toEqual(['question:eu-fees-de', 'topic:interchange-caps']);
    const ben = peopleOf(euLive.board, reader)[1];
    expect(ben.rows.map((row) => row.claims.map((claim) => claim.id))).toEqual([[], ['clm_ben_orders', 'clm_ben_wait_fees']]);
    const signIn = {...euLive.board.sessions[0], id: 'ses_console', device: {name: 'Firefox', kind: 'web_console' as const}, host_kind: 'console'};
    const people = peopleOf({...euLive.board, sessions: [...euLive.board.sessions, signIn]}, reader);
    expect(people.flatMap((person) => person.rows).length).toBe(6);
  });

  it('says what a session does, a run step only from the step it runs (R16.24), and when a stale session’s claim lapses', () => {
    const reader = readerIn(euLive);
    const rows = peopleOf(euLive.board, reader).flatMap((person) => person.rows);
    expect(rows.map((row) => sessionDoes(row, now, ZONE))).toEqual([
      {text: 'Drafting 3 Fees by country', tone: 'plain'},
      {text: 'Fact check, step 6 of 8', tone: 'plain'},
      {text: 'Recompute EU volumes on v13', tone: 'plain'},
      // Ana's chat owns the run: its own title, with no step added.
      {text: 'Rechecks DE and FR fees for step 6', tone: 'plain'},
      {text: 'No activity for 18 min', tone: 'quiet'},
      {text: 'Its claim lapses at 10:43', tone: 'warn'},
    ]);
    // Where each works goes on the line under it, before its pills.
    expect(rows.map((row) => sessionWhere(row.session))).toEqual(['EU fee report.docx', 'EU fee benchmarks', 'sales.orders', 'EU fee benchmarks', null, null]);
    // A board from before run_steps names no step.
    expect(sessionDoes({...rows[1], runStep: undefined}, now, ZONE).text).toBe('Fact check');
  });

  it('warns under a claim of this chat with less than 10 minutes left', () => {
    const reader = readerIn(euLive);
    const lea = peopleOf(euLive.board, reader)[0];
    const warnings = Object.fromEntries(lea.rows[0].claims.map((claim) => [claim.id, leaseWarning(claim, reader, now)]));
    expect(warnings).toEqual({clm_lea_market: null, clm_lea_fees: 'lapses in 6 min unless you use this chat'});
    // Exactly 10 minutes left says nothing yet; a second less warns (ADR 0040).
    const fees = lea.rows[0].claims.find((claim) => claim.id === 'clm_lea_fees')!;
    const left = (seconds: number) => ({...fees, lease_end: {at: new Date(now.getTime() + seconds * 1000).toISOString(), seconds_remaining: seconds}});
    expect(leaseWarning(left(600), reader, now)).toBeNull();
    expect(leaseWarning(left(599), reader, now)).toBe('lapses in 9 min unless you use this chat');
  });

  it('names a coding session by its device, and the reader’s by what it is', () => {
    const reader = readerIn(payments);
    const lea = peopleOf(payments.board, reader).find((person) => person.isReader)!;
    expect(lea.rows.map((row) => sessionTitle(row.session, reader))).toEqual([
      {who: 'You', agent: 'Claude Cowork, this chat'},
      {who: 'You', agent: 'Claude Code on lea-mbp'},
    ]);
    expect(peopleOf(paymentsChatOnly.board, reader).find((person) => person.isReader)!.rows.length).toBe(1);
  });

  it('counts people, not sessions, for the fold', () => {
    expect(peopleOf(euCrowded.board, readerIn(euCrowded)).length).toBe(7);
  });
});

describe('the header’s freshness', () => {
  it('says the time of baton’s last answer, or how far behind the board is', () => {
    const at = '2026-12-21T09:42:05Z';
    expect(freshness({phase: 'live', at, pausedAt: null}, ZONE)).toEqual({text: 'Updated 10:42:05', tone: 'live'});
    expect(freshness({phase: 'loading', at: null, pausedAt: null}, ZONE)).toEqual({text: 'Loading…', tone: 'quiet'});
    expect(freshness({phase: 'updating', at, pausedAt: null}, ZONE)).toEqual({text: 'Updating…', tone: 'quiet'});
    expect(freshness({phase: 'resuming', at, pausedAt: '2026-12-21T09:44:00Z'}, ZONE)).toEqual({text: 'Paused at 10:44, updating…', tone: 'paused'});
    expect(freshness({phase: 'stale', at, pausedAt: null}, ZONE)).toEqual({text: 'Not updated since 10:42:05', tone: 'warn'});
  });
});

describe('a board baton refused', () => {
  it('says what to do for each refusal of the whole board, in the host’s name', () => {
    expect(boardProblem(problem('unauthorized', 401), {host: 'Claude', project: 'acme/ledger'})).toEqual({
      icon: 'log-in',
      tone: 'info',
      title: 'Your baton sign-in ended',
      body: 'Open baton in your chat app’s connector settings and connect again. Your records in baton are kept.',
    });
    expect(boardProblem(problem('forbidden'), {host: 'Claude', project: 'acme/ledger'})?.title).toBe('You cannot see acme/ledger');
    expect(boardProblem(problem('surface-disabled'), {host: 'ChatGPT', project: null})?.title).toBe('ChatGPT is turned off for your organization');
    // The token ended: where to make a new one, by the names the console shows today.
    expect(boardProblem(problem('token-expired', 401, {detail: 'The connector token ended on 2027-01-19.'}), {host: 'Claude', project: null})).toMatchObject({
      title: 'Your baton connector token ended',
      body: 'Make a new one in baton under My agents, Connect in your chats, and paste it into Claude’s connector settings. Your Claude Code and Codex sessions keep working.',
    });
    expect(boardProblem(problem('rate-limited', 429), {host: 'Claude', project: null})).toBeNull();
  });

  it('names whom to ask as the organization’s setting says: its admins, its own text, or the console', () => {
    const off = (contact: Problem['contact']) => problem('surface-disabled', 403, {organization: ORGANIZATION, contact});
    expect(boardProblem(off(acmeContact('admins')), {host: 'Claude', project: null})).toEqual({
      icon: 'plug',
      tone: 'info',
      title: 'Claude connectors are off for Acme',
      body: 'Ask Omar Haddad or Lea Park, Acme’s admins, to turn on Claude connectors. Your Claude Code and Codex sessions keep working.',
    });
    expect(boardProblem(off(acmeContact('admins')), {host: 'ChatGPT', project: null})).toMatchObject({
      title: 'ChatGPT is turned off for Acme',
      body: 'Ask Omar Haddad or Lea Park, Acme’s admins, to turn it on. Your Claude Code and Codex sessions keep working.',
    });
    expect(boardProblem(off({setting: 'admins', admins: [{display_name: 'Omar Haddad'}], text: null}), {host: 'Claude', project: null})?.body).toBe(
      'Ask Omar Haddad, Acme’s admin, to turn on Claude connectors. Your Claude Code and Codex sessions keep working.',
    );
    const three = {setting: 'admins' as const, admins: [{display_name: 'Omar Haddad'}, {display_name: 'Lea Park'}, {display_name: 'Tom Nguyen'}], text: null};
    expect(boardProblem(off(three), {host: 'Claude', project: null})?.body).toBe('Ask Omar Haddad, Lea Park or Tom Nguyen, Acme’s admins, to turn on Claude connectors. Your Claude Code and Codex sessions keep working.');
    // Nobody, the default (D521), and admins with no active admin: the console lists them.
    expect(boardProblem(off(acmeContact('nobody')), {host: 'Claude', project: null})?.body).toBe('Ask an admin of Acme; the console lists them. Your Claude Code and Codex sessions keep working.');
    expect(boardProblem(off({setting: 'admins', admins: [], text: null}), {host: 'Claude', project: null})?.body).toBe('Ask an admin of Acme; the console lists them. Your Claude Code and Codex sessions keep working.');
    expect(boardProblem(off(acmeContact('text')), {host: 'Claude', project: null})).toMatchObject({
      title: 'Claude connectors are off for Acme',
      body: 'Acme says whom to ask: the IT service desk, #it-help. Your Claude Code and Codex sessions keep working.',
    });
  });

  it('stays general when baton names no organization or contact, and names the organization alone when it has no contact yet', () => {
    expect(boardProblem(problem('surface-disabled'), {host: 'Claude', project: null})?.body).toBe('Ask your organization’s admins to turn Claude connectors on in baton. Your Claude Code and Codex sessions keep working.');
    // A server from before the setting sends the organization without a contact.
    expect(boardProblem(problem('surface-disabled', 403, {organization: ORGANIZATION}), {host: 'Claude', project: null})).toMatchObject({
      title: 'Claude connectors are off for Acme',
      body: 'Ask an admin of Acme; the console lists them. Your Claude Code and Codex sessions keep working.',
    });
  });

  it('says in place why an action did not go through, and nothing for a prompt the member canceled', () => {
    expect(actionProblem({canceled: true}, {host: 'Claude'})).toBeNull();
    expect(actionProblem({blocked: true}, {host: 'Claude'})).toBe(
      'Claude did not allow this action. Your plan or settings may allow only reading; you can still use the board, or answer in the baton console.',
    );
    expect(actionProblem({problem: problem('unavailable', 503)}, {host: 'Claude'})).toBe('baton did not answer. Nothing changed; try again in a moment.');
    expect(actionProblem({problem: problem('claim-no-longer-held', 409)}, {host: 'Claude'})).toBe('This claim already ended. Nothing changed.');
    expect(actionProblem({problem: problem('surface-disabled', 403, {organization: ORGANIZATION, contact: acmeContact('admins')})}, {host: 'Claude'})).toBe(
      'Claude connectors are off for Acme. Ask Omar Haddad or Lea Park, Acme’s admins, to turn them on.',
    );
    expect(actionProblem({problem: problem('surface-disabled', 403, {organization: ORGANIZATION, contact: acmeContact('nobody')})}, {host: 'Claude'})).toBe(
      'Claude connectors are off for Acme. Ask an admin of Acme; the console lists them.',
    );
    expect(actionProblem({problem: problem('surface-disabled', 403, {organization: ORGANIZATION, contact: acmeContact('text')})}, {host: 'ChatGPT'})).toBe(
      'ChatGPT is turned off for Acme. Acme says whom to ask: the IT service desk, #it-help.',
    );
  });
});

describe('what the live region says', () => {
  it('summarizes what changed, and says nothing when nothing did', () => {
    const reader = readerIn(euLive);
    expect(changeSummary(euLive.board, euLive.board, reader)).toEqual({events: [], summary: null});
    expect(changeSummary(euLive.board, euQuiet.board, reader)).toEqual({events: [], summary: 'Board updated: 2 claims changed.'});
  });

  it('keeps a handoff’s arrival as its own sentence, apart from the summary a newer one replaces', () => {
    // Two claims ended, one changed its lease and one is new; Ben's Codex, Ben's fact check and Ana's Claude Code ended.
    expect(changeSummary(euQuiet.board, benHandoff.board, readerOf(null, benHandoff.board))).toEqual({
      events: ['A handoff from Lea Park arrived.'],
      summary: 'Board updated: 4 claims changed, 3 sessions ended.',
    });
  });
});
