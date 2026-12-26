// Acme's surfaces and whom a refused agent's member is told to ask (R38.25, console.md, D567): PATCH /v1/organization
// with surface_contact as updateOrganization takes it. Admins only, with a console sign-in under 15 minutes old, a
// reason of 10 to 2,000 characters and If-Match; the text trimmed of its spaces and refused with 422 validation as the
// server refuses it (the Security engineer's set, D609, unassigned code points included). The organization record is
// the core world's, so GET /v1/organization and GET /v1/me read what was saved. Test data only.
import type {RouteModule, Scenario} from '../server.ts';
import {members, organization, type Person} from '../world.ts';

const REFUSED = new RegExp(
  // Each code point is refused on its own, combining marks too (U+034F, the variation selectors): nothing combines.
  // eslint-disable-next-line no-misleading-character-class
  '[\\u0000-\\u001f\\u007f-\\u009f\\u00ad\\u034f\\u0600-\\u0605\\u061c\\u06dd\\u070f\\u0890-\\u0891\\u08e2\\u115f-\\u1160\\u17b4-\\u17b5\\u180b-\\u180f' +
    '\\u200b-\\u200f\\u2028-\\u202e\\u2060-\\u206f\\u3164\\ud800-\\uf8ff\\ufe00-\\ufe0f\\ufeff\\uffa0\\ufff0-\\ufffb\\u{110bd}\\u{110cd}\\u{13430}-\\u{1343f}' +
    '\\u{1bca0}-\\u{1bca3}\\u{1d173}-\\u{1d17a}\\u{e0000}-\\u{e0fff}\\u{f0000}-\\u{ffffd}\\u{100000}-\\u{10fffd}\\p{Cn}]',
  'u',
);
const DETAIL = 'The contact text is 1 to 200 characters on one line, with no control, hidden or bidirectional character.';

/** Each scenario's surfaces and setting: Claude connectors off (AC-450), a saved contact, and every surface on (AC-448). */
export function reset(_reader: Person, scenario: Scenario): void {
  const surfaces = {claude_connectors: true, chatgpt_app: false, api_tokens: true};
  if (scenario === 'surfaces-connectors-off' || scenario === 'surfaces-desk') surfaces.claude_connectors = false;
  if (scenario === 'surfaces-on') surfaces.chatgpt_app = true;
  organization.surfaces = surfaces;
  organization.surface_contact = scenario === 'surfaces-desk' ? {setting: 'text', text: 'the IT service desk.'} : {setting: 'nobody', text: null};
  organization.version = 3;
}

const surfaces: RouteModule = async ({path, method, request, reader, freshAdmin, body, json, problem}) => {
  if (path !== '/v1/organization' || method !== 'PATCH') return false;
  if (members[reader].org_role !== 'admin') return (problem(403, 'forbidden'), true);
  if (!freshAdmin) return (problem(403, 'recent-sign-in-required'), true);
  if (request.headers['if-match'] !== `"${organization.version}"`) return (problem(412, 'stale-version'), true);
  const input = await body();
  const reason = typeof input['reason'] === 'string' ? input['reason'].trim() : '';
  if (reason.length < 10 || reason.length > 2000) return (problem(422, 'validation', {detail: 'A reason is 10 to 2,000 characters.', errors: [{pointer: '/reason', message: 'length'}]}), true);
  const contact = input['surface_contact'] as {setting?: unknown; text?: unknown} | undefined;
  if (contact) {
    const setting = contact.setting;
    if (setting !== 'nobody' && setting !== 'admins' && setting !== 'text') return (problem(422, 'validation', {errors: [{pointer: '/surface_contact/setting', message: 'enum'}]}), true);
    if (setting === 'text') {
      const text = typeof contact.text === 'string' ? contact.text.replace(/^ +| +$/g, '') : '';
      const length = [...text].length;
      if (length < 1 || length > 200 || /^\s|\s$/u.test(text) || REFUSED.test(text)) return (problem(422, 'validation', {detail: DETAIL, errors: [{pointer: '/surface_contact/text', message: 'format'}]}), true);
      organization.surface_contact = {setting, text};
    } else {
      if (contact.text !== null && contact.text !== undefined) return (problem(422, 'validation', {errors: [{pointer: '/surface_contact/text', message: 'only with setting text'}]}), true);
      organization.surface_contact = {setting, text: null};
    }
  }
  organization.version += 1;
  json(200, organization, {ETag: `"${organization.version}"`});
  return true;
};

export default surfaces;
