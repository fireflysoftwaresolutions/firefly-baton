// A mock MCP Apps host (2026-01-26) for the live board: a page that frames the built board in a sandboxed iframe,
// as Claude and ChatGPT do, and plays the host's side of the bridge from the fixture worlds: ui/initialize, the
// tool's input and result, baton_board (as baton answers it: each text a person wrote in its frame, as written in
// _meta) and baton_inbox, and the member's writes, which it records. The Playwright flows serve it through
// page.route; `node e2e/live-board-host.ts [port]` serves it on 127.0.0.1 for dev visual.
//
//   ?state=live|answered|asked-only|handed-over|none|empty|first|granted|many|ben|ben-accepted|pay|pay-chat-only
//         |no-project   a fixture world
//         |loading|stale|error|paused|signed-out|token-ended|off|not-allowed|no-host   a moment of the host
//   &theme=light|dark (default: the browser's color scheme)
//   &csp=spec   frame the board under the content security policy MCP Apps 2026-01-26 hosts build (font-src 'self'
//               and no data: fonts), to see it in its fallback font
//   &font=system   as on a machine without Manrope installed: the stack without it (with csp=spec, the fallback)
import {existsSync, readFileSync, readdirSync, statSync} from 'node:fs';
import {createServer} from 'node:http';
import {dirname, join, relative} from 'node:path';
import {fileURLToPath} from 'node:url';
import {boardAnswer} from '../projects/live-board/testing/board-answer.ts';
import {ORGANIZATION, WORLDS, acmeContact} from '../projects/live-board/testing/worlds.ts';

const here = dirname(fileURLToPath(import.meta.url));
const consoleRoot = join(here, '..');
export const BOARD_FILE = join(consoleRoot, 'dist', 'live-board', 'mcp-app', 'index.html');
/** What the board's build reads: its own sources and build step, baton-ui's sources and the workspace's settings. */
export const BOARD_SOURCES = ['projects/live-board/src', 'projects/live-board/build', 'projects/live-board/tsconfig.app.json', 'projects/baton-ui/src', 'angular.json'].map((path) => join(consoleRoot, path));

/**
 * The policy a host builds for the frame from the board's metadata (MCP Apps 2026-01-26, CSP Construction from
 * Metadata, no connect or resource domains declared): fonts only from 'self', so the inlined data: font is refused.
 */
export const SPEC_FRAME_CSP = "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; font-src 'self'; media-src 'self' data:; frame-src 'none'; object-src 'none'; base-uri 'self'";

/** baton-ui's sans stack without Manrope: what a member sees when the host refuses the font and none is installed. */
const SYSTEM_STACK = 'system-ui, -apple-system, "Segoe UI", Arial, sans-serif';

const files = (path: string): string[] => (statSync(path).isDirectory() ? readdirSync(path).flatMap((name) => files(join(path, name))) : [path]);

/**
 * Why the build cannot be tested: it is missing, or a source changed after it (the newest such file); null when it is
 * current. The flows test the built file, so a stale one would test code that is not there any more.
 */
export function staleBuild(build: string = BOARD_FILE, sources: readonly string[] = BOARD_SOURCES): string | null {
  if (!existsSync(build)) return `No live board build at ${relative(process.cwd(), build)}: run npm run build:board first.`;
  const built = statSync(build).mtimeMs;
  const newer = sources
    .filter((path) => existsSync(path))
    .flatMap(files)
    .map((path) => ({path, at: statSync(path).mtimeMs}))
    .filter((one) => one.at > built)
    .sort((a, b) => b.at - a.at)[0];
  return newer ? `The live board build is older than ${relative(process.cwd(), newer.path)}: run npm run build:board again.` : null;
}

/** The built board, or a clear refusal when it was not built. */
export function boardHtml(): string {
  if (!existsSync(BOARD_FILE)) throw new Error(`No live board build at ${BOARD_FILE}: run npm run build:board first.`);
  return readFileSync(BOARD_FILE, 'utf8');
}

/**
 * The fixture worlds with each board as `baton_board` answers it (`boardAnswer`): the snapshot with every text a person
 * or agent wrote in its frame, which a host may hand the model, and the texts as written in `boardMeta`, the answer's
 * `_meta`, which the board puts back before it shows them.
 */
function answeredWorlds() {
  return Object.fromEntries(
    Object.entries(WORLDS).map(([name, world]) => {
      const {structuredContent, _meta} = boardAnswer(world.board);
      return [name, {...world, board: structuredContent, boardMeta: _meta}];
    }),
  );
}

/** The host page; `board` is the address the frame loads the board from. */
export function hostPage(board: string): string {
  const worlds = JSON.stringify(answeredWorlds()).replace(/</g, '\\u003c');
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mock host · baton board</title>
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; background: #e9e7e1; font: 14px/20px system-ui, sans-serif; }
  body.dark { background: #1d1e1a; }
  iframe { display: block; width: 100%; height: 160px; border: 0; background: transparent; }
</style>
</head>
<body>
<iframe id="app" title="baton board" sandbox="allow-scripts" src="${board}"></iframe>
<script>
const WORLDS = ${worlds};
const params = new URLSearchParams(location.search);
const state = params.get('state') || 'live';
const theme = params.get('theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
document.body.classList.toggle('dark', theme === 'dark');
const MOMENTS = {loading: 'live', stale: 'live', error: 'live', paused: 'none', 'signed-out': 'live', 'token-ended': 'live', off: 'live', 'not-allowed': 'live', 'no-host': 'live'};
const problem = (slug, status, detail) => ({type: 'https://baton.firefly.dev/problems/' + slug, title: slug, status, slug, ...(detail ? {detail} : {})});
const REFUSALS = {'signed-out': problem('unauthorized', 401), 'token-ended': problem('token-expired', 401, 'The connector token ended.'), off: {...problem('surface-disabled', 403), organization: ${JSON.stringify(ORGANIZATION)}, contact: ${JSON.stringify(acmeContact('admins'))}}, 'not-allowed': problem('forbidden', 403)};
/** The world the board answers from after a write that went through, by the state and the tool. */
const AFTER = {ben: {baton_handoff_respond: 'ben-accepted'}, live: {baton_handoff: 'handed-over', baton_answer: 'answered'}};
const frame = document.getElementById('app');
const host = (window.mockHost = {
  state,
  world: WORLDS[MOMENTS[state] || state] || WORLDS.live,
  calls: [],
  links: [],
  boardReads: 0,
  /** How the next write is answered: ok, canceled, blocked, or a problem slug. */
  writeAnswer: 'ok',
});
const send = (message) => frame.contentWindow.postMessage(message, '*');
const reply = (id, body) => send({jsonrpc: '2.0', id, ...body});
const notify = (method, params) => send({jsonrpc: '2.0', method, params});
host.notify = notify;

function board(id, args) {
  host.boardReads += 1;
  const reads = host.boardReads;
  if (state === 'loading') return;
  if (REFUSALS[state]) return reply(id, {result: {isError: true, structuredContent: {problem: REFUSALS[state]}, content: [{type: 'text', text: REFUSALS[state].title}]}});
  if (state === 'error') return reply(id, {error: {code: -32603, message: 'The connector did not answer'}});
  if (state === 'stale' && reads > 1) return reply(id, {result: {isError: true, structuredContent: {problem: problem('unavailable', 503)}, content: [{type: 'text', text: 'unavailable'}]}});
  if (state === 'paused' && reads > 1) return; // shown again: the read is out, the header says so
  const snapshot = {...host.world.board, changed: args.since !== host.world.board.cursor, ...(state === 'stale' ? {refresh_seconds: 0.2} : {})};
  reply(id, {result: {structuredContent: snapshot, _meta: host.world.boardMeta, content: [{type: 'text', text: 'board'}]}});
  if (state === 'paused' && reads === 1) {
    setTimeout(() => notify('ui/notifications/host-context-changed', {displayMode: 'hidden'}), 50);
    setTimeout(() => notify('ui/notifications/host-context-changed', {displayMode: 'inline'}), 300);
  }
}

function write(id, name, args) {
  const answer = host.writeAnswer;
  host.writeAnswer = 'ok';
  if (answer === 'canceled') return reply(id, {error: {code: -32000, message: 'User canceled the tool call'}});
  if (answer === 'blocked') return reply(id, {error: {code: -32603, message: 'Tool calls from apps are not allowed'}});
  if (answer !== 'ok') return reply(id, {result: {isError: true, structuredContent: {problem: problem(answer, 409)}, content: [{type: 'text', text: answer}]}});
  const after = (AFTER[state] || {})[name];
  if (after) host.world = WORLDS[after];
  reply(id, {result: {structuredContent: {}, content: [{type: 'text', text: 'done'}]}});
}

addEventListener('message', (event) => {
  if (event.source !== frame.contentWindow) return;
  const message = event.data || {};
  if (message.jsonrpc !== '2.0') return;
  switch (message.method) {
    case 'ui/initialize':
      if (state === 'no-host') return;
      return reply(message.id, {result: {protocolVersion: '2026-01-26', hostInfo: {name: 'Claude Desktop', version: '1'}, hostCapabilities: {openLinks: {}}, hostContext: {theme, displayMode: 'inline', timeZone: 'Europe/Madrid', locale: 'en-US', platform: 'desktop'}}});
    case 'ui/notifications/initialized':
      notify('ui/notifications/tool-input', {arguments: host.world.input});
      return notify('ui/notifications/tool-result', {content: [{type: 'text', text: host.world.status.text}], structuredContent: host.world.status.structured || undefined});
    case 'ui/notifications/size-changed':
      frame.style.height = Math.max(120, message.params.height) + 'px';
      return;
    case 'ui/open-link':
      host.links.push(message.params.url);
      return reply(message.id, {result: {}});
    case 'tools/call': {
      const {name, arguments: args = {}} = message.params || {};
      host.calls.push({name, arguments: args});
      if (name === 'baton_board') return board(message.id, args);
      if (name === 'baton_inbox') return reply(message.id, {result: {structuredContent: {items: host.world.approvals, next_cursor: null}}});
      return write(message.id, name, args);
    }
  }
});
</script>
</body>
</html>`;
}

/** Serves the host page at / and the built board at /board/index.html, on 127.0.0.1. */
export function serve(port: number) {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', `http://127.0.0.1:${port}`);
    if (url.pathname === '/board/index.html') {
      const spec = url.searchParams.get('csp') === 'spec' ? {'content-security-policy': SPEC_FRAME_CSP} : {};
      const html = url.searchParams.get('font') === 'system' ? boardHtml().replace('</head>', `<style>:root{--font-sans:${SYSTEM_STACK}}</style></head>`) : boardHtml();
      response.writeHead(200, {'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store', ...spec});
      response.end(html);
      return;
    }
    if (url.pathname === '/') {
      const board = new URLSearchParams([...url.searchParams].filter(([key]) => key === 'csp' || key === 'font')).toString();
      response.writeHead(200, {'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store'});
      response.end(hostPage(board ? `/board/index.html?${board}` : '/board/index.html'));
      return;
    }
    response.writeHead(404).end();
  });
  server.listen(port, '127.0.0.1', () => console.log(`mock host for the live board: http://127.0.0.1:${port}/?state=live`));
  return server;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) serve(Number(process.argv[2] ?? 4290));
