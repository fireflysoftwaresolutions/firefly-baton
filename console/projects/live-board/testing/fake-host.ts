import type {Problem} from '../../baton-ui/src/lib/api';
import type {BridgeTransport} from '../src/app/bridge';
import type {HostContext, ToolResult} from '../src/app/mcp-types';
import {boardAnswer} from './board-answer';
import type {World} from './worlds';

export {boardAnswer};

export interface ToolCall {
  readonly name: string;
  readonly arguments: Record<string, unknown>;
}

/** How the host answers the next write: through, the member canceled its prompt, the host blocks writes, or baton refuses. */
export type WriteAnswer = {readonly kind: 'ok'; readonly result?: unknown} | {readonly kind: 'canceled'} | {readonly kind: 'blocked'} | {readonly kind: 'problem'; readonly problem: Problem} | {readonly kind: 'held'};

/**
 * The host's side of the frame for component tests: it answers `ui/initialize`, sends the tool's input and result,
 * answers `baton_board` (as baton sends it, `boardAnswer`) and `baton_inbox` from a world, records every call and
 * answers writes as told. Messages
 * arrive a task later, as `postMessage` delivers them.
 */
export class FakeHost implements BridgeTransport {
  readonly calls: ToolCall[] = [];
  readonly links: string[] = [];
  readonly sizes: {width: number; height: number}[] = [];
  /** The next answers of baton_board, in order, before the world's: a problem, a failed call, or no answer at all. */
  readonly boardAnswers: ('timeout' | 'error' | Problem)[] = [];
  writeAnswer: WriteAnswer = {kind: 'ok'};
  /** Answers a held write as done: the write waits until a test calls it, so the test sees the button at work. */
  release: (() => void) | null = null;
  /** After a write that went through, the board answers from this world. */
  afterWrite: World | null = null;
  /** False plays a page outside a chat app: nothing answers ui/initialize. */
  answersInitialize = true;
  private handler: ((data: unknown) => void) | null = null;

  constructor(
    public world: World,
    private readonly context: HostContext = {theme: 'light', timeZone: 'Europe/Madrid', locale: 'en-US', displayMode: 'inline'},
    private readonly info = {name: 'Claude Desktop', version: '1'},
  ) {}

  listen(handler: (data: unknown) => void): () => void {
    this.handler = handler;
    return () => (this.handler = null);
  }

  post(message: unknown): void {
    const sent = message as {id?: number; method?: string; params?: Record<string, unknown>};
    setTimeout(() => this.receive(sent));
  }

  /** A notification from the host, such as a context change. */
  notify(method: string, params: Record<string, unknown>): void {
    setTimeout(() => this.handler?.({jsonrpc: '2.0', method, params}));
  }

  callsOf(name: string): ToolCall[] {
    return this.calls.filter((call) => call.name === name);
  }

  private reply(id: number | undefined, body: {result?: unknown; error?: {code: number; message: string}}): void {
    if (id === undefined) return;
    this.handler?.({jsonrpc: '2.0', id, ...body});
  }

  private receive(sent: {id?: number; method?: string; params?: Record<string, unknown>}): void {
    switch (sent.method) {
      case 'ui/initialize':
        if (!this.answersInitialize) return;
        this.reply(sent.id, {result: {protocolVersion: '2026-01-26', hostInfo: this.info, hostCapabilities: {}, hostContext: this.context}});
        return;
      case 'ui/notifications/initialized':
        this.handler?.({jsonrpc: '2.0', method: 'ui/notifications/tool-input', params: {arguments: this.world.input}});
        this.handler?.({jsonrpc: '2.0', method: 'ui/notifications/tool-result', params: this.statusResult()});
        return;
      case 'ui/notifications/size-changed':
        this.sizes.push(sent.params as {width: number; height: number});
        return;
      case 'ui/open-link':
        this.links.push(String(sent.params?.['url']));
        this.reply(sent.id, {result: {}});
        return;
      case 'tools/call':
        this.tool(sent.id, String(sent.params?.['name']), (sent.params?.['arguments'] as Record<string, unknown>) ?? {});
        return;
    }
  }

  private statusResult(): ToolResult {
    return {content: [{type: 'text', text: this.world.status.text}], structuredContent: this.world.status.structured ?? undefined};
  }

  private tool(id: number | undefined, name: string, args: Record<string, unknown>): void {
    this.calls.push({name, arguments: args});
    if (name === 'baton_board') {
      const next = this.boardAnswers.shift();
      if (next === 'timeout') return;
      if (next === 'error') {
        this.reply(id, {error: {code: -32603, message: 'The connector did not answer'}});
        return;
      }
      if (next) {
        this.reply(id, {result: {isError: true, structuredContent: {problem: next}, content: [{type: 'text', text: next.title}]}});
        return;
      }
      const board = this.world.board;
      const sent = boardAnswer({...board, changed: args['since'] !== board.cursor});
      this.reply(id, {result: {...sent, content: [{type: 'text', text: 'board'}]}});
      return;
    }
    if (name === 'baton_inbox') {
      this.reply(id, {result: {structuredContent: {items: this.world.approvals, next_cursor: null}}});
      return;
    }
    const answer = this.writeAnswer;
    this.writeAnswer = {kind: 'ok'};
    switch (answer.kind) {
      case 'canceled':
        this.reply(id, {error: {code: -32000, message: 'User canceled the tool call'}});
        return;
      case 'blocked':
        this.reply(id, {error: {code: -32603, message: 'Tool calls from apps are not allowed on this plan'}});
        return;
      case 'problem':
        this.reply(id, {result: {isError: true, structuredContent: {problem: answer.problem}, content: [{type: 'text', text: answer.problem.title}]}});
        return;
      case 'held':
        this.release = () => {
          this.release = null;
          this.reply(id, {result: {structuredContent: {}, content: [{type: 'text', text: 'done'}]}});
        };
        return;
      default:
        if (this.afterWrite) this.world = this.afterWrite;
        this.reply(id, {result: {structuredContent: answer.result ?? {}, content: [{type: 'text', text: 'done'}]}});
    }
  }
}
