// Choosing an organization after one sign-in (D160): the person belongs to Acme, Firefly Studio and Northwind, where
// their membership is not active. The server calls it before its sign-in check, because the choice runs on the
// pending sign-in; the `signed-out` scenario plays one that ran out.
import type {RouteModule, Scenario} from '../server.ts';

const ORGANIZATIONS = [
  {slug: 'acme', name: 'Acme'},
  {slug: 'firefly-studio', name: 'Firefly Studio'},
  {slug: 'northwind', name: 'Northwind'},
];

export function chooseOrganization(path: string, method: string, scenario: Scenario, json: (status: number, body: unknown, headers?: Record<string, string>) => void, problem: (status: number, slug: string) => void): boolean {
  if (path === '/auth/organizations' && method === 'GET') {
    if (scenario === 'signed-out') return (problem(401, 'unauthorized'), true);
    if (scenario === 'error') return (problem(503, 'unavailable'), true);
    json(200, {items: ORGANIZATIONS});
    return true;
  }
  const choose = /^\/auth\/organizations\/([^/:]+):choose$/.exec(path);
  if (choose && method === 'POST') {
    const found = ORGANIZATIONS.find((one) => one.slug === choose[1]);
    if (!found) return (problem(404, 'not-found'), true);
    if (found.slug === 'northwind') return (problem(403, 'membership-inactive'), true);
    // The chosen organization's console session starts here, as the BFF's cookie does.
    json(200, {organization: found, return_to: '/board'}, {'Set-Cookie': 'baton_session=fixture; Path=/; HttpOnly; SameSite=Lax'});
    return true;
  }
  return false;
}

// Every other request goes on to the route modules; this one has nothing more to answer.
const organizations: RouteModule = () => false;
export default organizations;
