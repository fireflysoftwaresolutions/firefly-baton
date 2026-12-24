import {InjectionToken} from '@angular/core';
import type {HostContext, HostInfo, ToolResult} from './mcp-types';

/**
 * The board's only way out of its frame: JSON-RPC 2.0 over `postMessage` with the host (MCP Apps 2026-01-26). The
 * board initializes, calls tools, asks the host to open a link and tells it its size; the host sends the tool's
 * input and result, context changes and a teardown. Nothing here reaches the network: the host does, as the member.
 */
export const PROTOCOL_VERSION = '2026-01-26';

/** Where messages go and come from: the parent frame in the browser, a fake host in tests. */
export interface BridgeTransport {
  post(message: unknown): void;
  /** Registers the handler for messages from the host; returns the function that removes it. */
  listen(handler: (data: unknown) => void): () => void;
}

/**
 * The parent frame. Only messages whose source is the parent count. The board cannot know the host's origin before
 * the host speaks (each host frames apps from its own sandbox origin), so its first message, `ui/initialize`, which
 * carries only the app's name and version, goes to any origin; the origin of the host's first answer is then the
 * only one the board posts to or listens to. A host whose frame has an opaque origin ("null") cannot be addressed by
 * origin, so the board keeps "*" there, and still listens to the parent only.
 */
export function parentTransport(view: Pick<Window, 'parent' | 'addEventListener' | 'removeEventListener'> = window): BridgeTransport {
  let origin = '*';
  return {
    // Only ui/initialize goes to "*"; then the answering origin, and "*" only for an opaque (null) host frame.
    // nosemgrep: javascript.browser.security.wildcard-postmessage-configuration.wildcard-postmessage-configuration
    post: (message) => view.parent.postMessage(message, origin),
    listen: (handler) => {
      const listener = (event: MessageEvent) => {
        if (event.source !== view.parent || view.parent === (view as unknown)) return;
        if (origin === '*' && event.origin && event.origin !== 'null') origin = event.origin;
        else if (origin !== '*' && event.origin !== origin) return;
        handler(event.data);
      };
      view.addEventListener('message', listener as EventListener);
      return () => view.removeEventListener('message', listener as EventListener);
    },
  };
}

export const BRIDGE_TRANSPORT = new InjectionToken<BridgeTransport>('BRIDGE_TRANSPORT', {factory: () => parentTransport()});

export interface InitializeResult {
  readonly protocolVersion: string;
  readonly hostInfo: HostInfo;
  readonly hostCapabilities?: Record<string, unknown>;
  readonly hostContext: HostContext;
}

/**
 * A call the host did not complete: the member canceled its confirmation, the host refused it (a read-only plan or
 * setting), or no answer came in time.
 */
export class HostError extends Error {
  constructor(
    readonly code: number,
    message: string,
    readonly timedOut = false,
  ) {
    super(message);
  }

  /**
   * The member closed or declined the host's confirmation: a choice, not a failure. MCP Apps 2026-01-26 gives no
   * error code for it, so the host's words decide, and only when they name the member as the one who said no: "denied"
   * or "rejected" alone is also how a host refuses writes it does not allow.
   */
  get canceled(): boolean {
    return !this.timedOut && (MEMBER_SAID_NO.test(this.message) || SAID_NO_BY_MEMBER.test(this.message));
  }
}

const NO = String.raw`(?:cancel(?:l)?ed|denied|declined|rejected|dismissed)`;
const MEMBER_SAID_NO = new RegExp(String.raw`\b(?:user|member)\b[^.:;]{0,40}\b${NO}\b`, 'i');
const SAID_NO_BY_MEMBER = new RegExp(String.raw`\b${NO}\b[^.:;]{0,20}\bby (?:the )?(?:user|member)\b`, 'i');

interface Pending {
  readonly resolve: (value: unknown) => void;
  readonly reject: (reason: unknown) => void;
  readonly timer: ReturnType<typeof setTimeout> | null;
}

type Params = Record<string, unknown>;
const TIMEOUT_CODE = -32001;

export class HostBridge {
  private nextId = 1;
  private readonly pending = new Map<number, Pending>();
  /** Until the handshake is done the host may not listen yet: the latest size waits for it. */
  private initialized = false;
  private heldSize: {width: number; height: number} | null = null;
  private readonly handlers = new Map<string, ((params: Params) => void)[]>();
  private readonly stop: () => void;

  constructor(private readonly transport: BridgeTransport) {
    this.stop = transport.listen((data) => this.receive(data));
  }

  async initialize(appInfo: {name: string; version: string}): Promise<InitializeResult> {
    const result = (await this.request('ui/initialize', {protocolVersion: PROTOCOL_VERSION, appInfo, appCapabilities: {availableDisplayModes: ['inline', 'fullscreen']}})) as InitializeResult;
    this.notify('ui/notifications/initialized', {});
    this.initialized = true;
    if (this.heldSize) this.sizeChanged(this.heldSize.width, this.heldSize.height);
    this.heldSize = null;
    return {...result, hostInfo: result.hostInfo ?? {name: 'the host'}, hostContext: result.hostContext ?? {}};
  }

  /** A tool call through the host, as the member. Writes wait for the member's confirmation, so only reads time out. */
  callTool(name: string, args: Params, options: {timeoutMs?: number} = {}): Promise<ToolResult> {
    return this.request('tools/call', {name, arguments: args}, options.timeoutMs) as Promise<ToolResult>;
  }

  /** The host opens the link, as it decides (the board has no window of its own to open). */
  async openLink(url: string): Promise<void> {
    await this.request('ui/open-link', {url});
  }

  /** Tells the host the board's size; before the handshake is done, keeps the latest for it. */
  sizeChanged(width: number, height: number): void {
    if (!this.initialized) {
      this.heldSize = {width, height};
      return;
    }
    this.notify('ui/notifications/size-changed', {width: Math.ceil(width), height: Math.ceil(height)});
  }

  on(method: string, handler: (params: Params) => void): void {
    this.handlers.set(method, [...(this.handlers.get(method) ?? []), handler]);
  }

  close(): void {
    this.stop();
    for (const pending of this.pending.values()) if (pending.timer) clearTimeout(pending.timer);
    this.pending.clear();
  }

  private request(method: string, params: Params, timeoutMs?: number): Promise<unknown> {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = timeoutMs
        ? setTimeout(() => {
            this.pending.delete(id);
            reject(new HostError(TIMEOUT_CODE, `${method} had no answer in ${timeoutMs} ms`, true));
          }, timeoutMs)
        : null;
      this.pending.set(id, {resolve, reject, timer});
      this.transport.post({jsonrpc: '2.0', id, method, params});
    });
  }

  private notify(method: string, params: Params): void {
    this.transport.post({jsonrpc: '2.0', method, params});
  }

  private receive(data: unknown): void {
    if (!data || typeof data !== 'object') return;
    const message = data as {jsonrpc?: unknown; id?: unknown; method?: unknown; params?: unknown; result?: unknown; error?: {code?: number; message?: string}};
    if (message.jsonrpc !== '2.0') return;
    if (typeof message.method === 'string') {
      const params = (message.params && typeof message.params === 'object' ? message.params : {}) as Params;
      if (message.id !== undefined && message.id !== null) {
        this.answer(message.id, message.method, params);
        return;
      }
      for (const handler of this.handlers.get(message.method) ?? []) handler(params);
      return;
    }
    if (typeof message.id !== 'number') return;
    const pending = this.pending.get(message.id);
    if (!pending) return;
    this.pending.delete(message.id);
    if (pending.timer) clearTimeout(pending.timer);
    if (message.error) pending.reject(new HostError(message.error.code ?? -32603, message.error.message ?? 'The host refused the call'));
    else pending.resolve(message.result);
  }

  /** Requests from the host: a teardown is answered at once (the board keeps nothing to save); others are unknown. */
  private answer(id: unknown, method: string, params: Params): void {
    if (method === 'ui/resource-teardown') {
      for (const handler of this.handlers.get(method) ?? []) handler(params);
      this.transport.post({jsonrpc: '2.0', id, result: {}});
      return;
    }
    this.transport.post({jsonrpc: '2.0', id, error: {code: -32601, message: 'Method not found'}});
  }
}

export const HOST_BRIDGE = new InjectionToken<HostBridge>('HOST_BRIDGE');
