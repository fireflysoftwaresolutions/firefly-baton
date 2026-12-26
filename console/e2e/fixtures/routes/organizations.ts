// Choosing an organization after one sign-in (D160): the person belongs to Acme, Firefly Studio and Northwind, where
// their membership is not active. The choice runs on the pending sign-in, not on a console session: GET
// /auth/login?choose=true plays a callback for a person of several organizations whose sign-in named none, and sets
// the pending sign-in cookie with its own CSRF cookie (D180). Both calls need the pending sign-in, and the choice
// needs the CSRF header that echoes its cookie; the `signed-out` scenario plays a pending sign-in that ran out.
import type {IncomingMessage, ServerResponse} from 'node:http';
import type {RouteModule, Scenario} from '../server.ts';
import {members, type Person} from '../world.ts';

const ORGANIZATIONS = [
  {slug: 'acme', name: 'Acme'},
  {slug: 'firefly-studio', name: 'Firefly Studio'},
  {slug: 'northwind', name: 'Northwind'},
];

/** The pending sign-in's CSRF token; the console session the choice creates gets the session's own (meOf). */
const SIGN_IN_CSRF = 'csrf-signin-fixture';
const SESSION_CSRF = 'csrf-fixture';

const cookie = (request: IncomingMessage, name: string): string | null => {
  for (const part of (request.headers.cookie ?? '').split(';')) {
    const [key, ...value] = part.trim().split('=');
    if (key === name) return value.join('=');
  }
  return null;
};

/** The login asks for the chooser: the fixture's stand-in for a person of several organizations naming none. */
export function startsPendingSignIn(url: URL): boolean {
  return url.searchParams.get('choose') === 'true' && !url.searchParams.get('organization');
}

/** The console path the pending sign-in opens once an organization is chosen, kept from the login as the server does. */
let pendingReturnTo = '/inbox';

/** What the callback sets for a pending sign-in: its cookie, its CSRF cookie, and no console session (D160, D180). */
export function startPendingSignIn(response: ServerResponse, returnTo: string): void {
  const back = returnTo.startsWith('/') && !returnTo.startsWith('//') ? returnTo : '/inbox';
  pendingReturnTo = back;
  response.writeHead(302, {
    Location: `/choose-organization?return_to=${encodeURIComponent(back)}`,
    'Set-Cookie': ['baton_signin=fixture; Path=/; HttpOnly; SameSite=Lax; Max-Age=300', `__Host-baton_csrf=${SIGN_IN_CSRF}; Path=/; Secure; SameSite=Lax`, 'baton_session=; Path=/; Max-Age=0'],
  });
  response.end();
}

interface Choice {
  readonly request: IncomingMessage;
  readonly response: ServerResponse;
  readonly path: string;
  readonly method: string;
  readonly scenario: Scenario;
  readonly reader: Person;
  readonly json: (status: number, body: unknown) => void;
  readonly problem: (status: number, slug: string, detail?: string) => void;
}

export function chooseOrganization({request, response, path, method, scenario, reader, json, problem}: Choice): boolean {
  if (!path.startsWith('/auth/organizations')) return false;
  if (scenario === 'signed-out' || cookie(request, 'baton_signin') !== 'fixture') return (problem(401, 'unauthorized'), true);
  if (path === '/auth/organizations' && method === 'GET') {
    if (scenario === 'error') return (problem(503, 'unavailable'), true);
    json(200, {items: ORGANIZATIONS, email: members[reader].email});
    return true;
  }
  const choose = /^\/auth\/organizations\/([^/:]+):choose$/.exec(path);
  if (choose && method === 'POST') {
    // The header must echo the pending sign-in's CSRF cookie, as chooseSignInOrganization checks (consoleCsrf).
    const token = cookie(request, '__Host-baton_csrf');
    if (!token || request.headers['x-baton-csrf'] !== token) return (problem(403, 'forbidden', 'missing CSRF header'), true);
    const found = ORGANIZATIONS.find((one) => one.slug === choose[1]);
    if (!found) return (problem(404, 'not-found'), true);
    if (found.slug === 'northwind') return (problem(403, 'membership-inactive'), true);
    // The chosen organization's console session starts here, with a new CSRF token, and the pending sign-in ends.
    response.writeHead(200, {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
      'Set-Cookie': ['baton_session=fixture; Path=/; HttpOnly; SameSite=Lax', 'baton_signin=; Path=/; Max-Age=0', `__Host-baton_csrf=${SESSION_CSRF}; Path=/; Secure; SameSite=Lax`],
    });
    response.end(JSON.stringify({organization: found, return_to: pendingReturnTo}));
    return true;
  }
  return false;
}

// Every other request goes on to the route modules; this one has nothing more to answer.
const organizations: RouteModule = () => false;
export default organizations;
