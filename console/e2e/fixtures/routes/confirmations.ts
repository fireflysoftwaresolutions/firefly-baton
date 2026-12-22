import type {RouteModule} from '../server.ts';
import {confirmations, type Confirmation} from '../worlds/confirmations.ts';
import {NOW} from '../world.ts';

let all: Map<string, Confirmation> = confirmations();

/** Every reset starts from the same confirmations; each request's member decides who may read it. */
export function reset(): void {
  all = confirmations();
}

/**
 * getPersonConfirmation, approvePersonConfirmation and declinePersonConfirmation (ADR 0047): only the confirmation's
 * member reads or answers it, anyone else gets 404; an answer to one that is not pending, or past its end by the
 * fixture's clock, is 409 transition-not-allowed. The server's own checks (console session, CSRF header) run first.
 */
const confirmationsRoute: RouteModule = async ({path, method, json, problem, reader, scenario}) => {
  const match = /^\/v1\/auth\/confirmations\/([^/:]+)(:approve|:decline)?$/.exec(path);
  if (!match) return false;
  const found = all.get(match[1]);
  if (!found || found.member !== reader) return (problem(404, 'not-found'), true);
  if (!match[2] && method === 'GET') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    if (scenario === 'slow') await new Promise((resolve) => setTimeout(resolve, 15_000));
    return (json(200, found.view), true);
  }
  if (match[2] && method === 'POST') {
    if (found.view.state !== 'pending' || Date.parse(found.view.expires_at) <= NOW.getTime()) return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    found.view = {...found.view, state: match[2] === ':approve' ? 'approved' : 'declined', decided_at: NOW.toISOString()};
    return (json(200, found.view), true);
  }
  return false;
};

export default confirmationsRoute;
