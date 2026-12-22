import {cookieValue} from './sign-in-csrf';

describe('cookieValue', () => {
  it('reads one cookie of the document’s cookie string by its exact name', () => {
    const cookies = 'other__Host-baton_csrf=wrong; theme=dark; __Host-baton_csrf=c%2Bsrf-7Hq';
    expect(cookieValue(cookies, '__Host-baton_csrf')).toBe('c+srf-7Hq');
    expect(cookieValue('__Host-baton_csrf=first;theme=dark', '__Host-baton_csrf')).toBe('first');
    expect(cookieValue('theme=dark', '__Host-baton_csrf')).toBeNull();
    expect(cookieValue('__Host-baton_csrf=', '__Host-baton_csrf')).toBeNull();
    expect(cookieValue('', '__Host-baton_csrf')).toBeNull();
  });
});
