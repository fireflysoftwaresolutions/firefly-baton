import {HostBridge, HostError, parentTransport, type BridgeTransport} from './bridge';

/** The host's end of the frame: it records what the board posts and answers or notifies on demand. */
class FakeHost implements BridgeTransport {
  readonly sent: Record<string, unknown>[] = [];
  private handler: ((data: unknown) => void) | null = null;
  post(message: unknown): void {
    this.sent.push(message as Record<string, unknown>);
  }
  listen(handler: (data: unknown) => void): () => void {
    this.handler = handler;
    return () => (this.handler = null);
  }
  deliver(data: unknown): void {
    this.handler?.(data);
  }
  last(method: string): Record<string, unknown> {
    const found = [...this.sent].reverse().find((one) => one['method'] === method);
    if (!found) throw new Error(`the board sent no ${method}`);
    return found;
  }
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('the bridge to the host (MCP Apps 2026-01-26)', () => {
  it('initializes with the protocol version and tells the host it is ready once the host answered', async () => {
    const host = new FakeHost();
    const bridge = new HostBridge(host);
    const ready = bridge.initialize({name: 'baton-board', version: '1'});
    const request = host.last('ui/initialize');
    expect(request['jsonrpc']).toBe('2.0');
    expect((request['params'] as {protocolVersion: string}).protocolVersion).toBe('2026-01-26');
    expect(host.sent.some((one) => one['method'] === 'ui/notifications/initialized')).toBe(false);
    host.deliver({jsonrpc: '2.0', id: request['id'], result: {protocolVersion: '2026-01-26', hostInfo: {name: 'Claude'}, hostContext: {theme: 'dark', timeZone: 'Europe/Madrid'}}});
    const answer = await ready;
    expect(answer.hostContext.theme).toBe('dark');
    expect(answer.hostInfo.name).toBe('Claude');
    expect(host.last('ui/notifications/initialized')['id']).toBeUndefined();
  });

  it('answers a tool call with the host’s result, and turns an error answer into a HostError', async () => {
    const host = new FakeHost();
    const bridge = new HostBridge(host);
    const read = bridge.callTool('baton_board', {project: 'acme/payments'});
    const call = host.last('tools/call');
    expect(call['params']).toEqual({name: 'baton_board', arguments: {project: 'acme/payments'}});
    host.deliver({jsonrpc: '2.0', id: call['id'], result: {structuredContent: {cursor: '7'}}});
    await expect(read).resolves.toEqual({structuredContent: {cursor: '7'}});

    const write = bridge.callTool('baton_release', {claim: 'clm_1', fencing_token: 3});
    const second = host.last('tools/call');
    expect(second['id']).not.toBe(call['id']);
    host.deliver({jsonrpc: '2.0', id: second['id'], error: {code: -32000, message: 'User canceled the tool call'}});
    const failure = await write.catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(HostError);
    expect((failure as HostError).canceled).toBe(true);
  });

  it('gives up on a read the host never answers, so the board can say it is stale', async () => {
    vi.useFakeTimers();
    try {
      const host = new FakeHost();
      const bridge = new HostBridge(host);
      const read = bridge.callTool('baton_board', {}, {timeoutMs: 15_000});
      const caught = read.catch((error: unknown) => error);
      vi.advanceTimersByTime(15_001);
      const failure = (await caught) as HostError;
      expect(failure).toBeInstanceOf(HostError);
      expect(failure.canceled).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it('passes the host’s notifications on, and answers a teardown so the host can close the frame', async () => {
    const host = new FakeHost();
    const bridge = new HostBridge(host);
    const results: unknown[] = [];
    bridge.on('ui/notifications/tool-result', (params) => results.push(params));
    host.deliver({jsonrpc: '2.0', method: 'ui/notifications/tool-result', params: {structuredContent: {session: null}}});
    host.deliver({jsonrpc: '2.0', id: 'teardown-1', method: 'ui/resource-teardown', params: {}});
    await tick();
    expect(results).toEqual([{structuredContent: {session: null}}]);
    expect(host.sent.at(-1)).toEqual({jsonrpc: '2.0', id: 'teardown-1', result: {}});
  });

  it('ignores what is not JSON-RPC and answers a request it does not know with Method not found', async () => {
    const host = new FakeHost();
    const bridge = new HostBridge(host);
    const seen: unknown[] = [];
    bridge.on('ui/notifications/host-context-changed', (params) => seen.push(params));
    host.deliver('hello');
    host.deliver({method: 'ui/notifications/host-context-changed', params: {theme: 'dark'}});
    host.deliver({jsonrpc: '2.0', id: 9, method: 'ui/unknown', params: {}});
    await tick();
    expect(seen).toEqual([]);
    expect(host.sent.at(-1)).toEqual({jsonrpc: '2.0', id: 9, error: {code: -32601, message: 'Method not found'}});
  });

  it('posts only to the origin of the host’s first answer, and listens to nothing else, once the host spoke', () => {
    const posted: {message: unknown; origin: string}[] = [];
    const parent = {postMessage: (message: unknown, origin: string) => posted.push({message, origin})};
    let listener: ((event: MessageEvent) => void) | null = null;
    const view = {parent, addEventListener: (_: string, handler: (event: MessageEvent) => void) => (listener = handler), removeEventListener: () => undefined} as unknown as Window;
    const transport = parentTransport(view);
    const heard: unknown[] = [];
    transport.listen((data) => heard.push(data));
    transport.post({first: true});
    const from = (origin: string, data: unknown, source: unknown = parent) => listener!({source, origin, data} as unknown as MessageEvent);
    from('https://sandbox.host.example', 'answer');
    transport.post({second: true});
    from('https://other.example', 'spoofed');
    from('https://sandbox.host.example', 'not the parent', {});
    from('https://sandbox.host.example', 'again');
    expect(posted.map((one) => one.origin)).toEqual(['*', 'https://sandbox.host.example']);
    expect(heard).toEqual(['answer', 'again']);
  });

  it('tells the host the board’s size only once the handshake is done, the latest size first', async () => {
    const host = new FakeHost();
    const bridge = new HostBridge(host);
    bridge.sizeChanged(300, 120);
    const ready = bridge.initialize({name: 'baton-board', version: '1'});
    bridge.sizeChanged(480.4, 612.6);
    expect(host.sent.some((one) => one['method'] === 'ui/notifications/size-changed')).toBe(false);
    host.deliver({jsonrpc: '2.0', id: host.last('ui/initialize')['id'], result: {protocolVersion: '2026-01-26', hostInfo: {name: 'Claude'}, hostContext: {}}});
    await ready;
    const methods = host.sent.map((one) => one['method']);
    expect(methods.slice(-2)).toEqual(['ui/notifications/initialized', 'ui/notifications/size-changed']);
    expect(host.last('ui/notifications/size-changed')['params']).toEqual({width: 481, height: 613});
    bridge.sizeChanged(480, 700);
    expect(host.last('ui/notifications/size-changed')['params']).toEqual({width: 480, height: 700});
  });

  it('takes only the member’s own no as a canceled prompt, never a host that refuses writes', () => {
    const canceled = (message: string, code = -32000) => new HostError(code, message).canceled;
    expect(canceled('User canceled the tool call')).toBe(true);
    expect(canceled('User denied the request')).toBe(true);
    expect(canceled('The user declined to run this tool')).toBe(true);
    expect(canceled('Rejected by the user')).toBe(true);
    expect(canceled('Permission denied: tool calls from apps are not allowed')).toBe(false);
    expect(canceled('Tool calls from apps are not allowed on this plan', -32603)).toBe(false);
    expect(canceled('Request rejected: the app is not allowed to write')).toBe(false);
    expect(new HostError(-32001, 'User canceled the tool call', true).canceled).toBe(false);
  });

  it('asks the host to open the console’s address', () => {
    const host = new FakeHost();
    const bridge = new HostBridge(host);
    void bridge.openLink('https://baton.acme.example/inbox');
    expect(host.last('ui/open-link')['params']).toEqual({url: 'https://baton.acme.example/inbox'});
  });
});
