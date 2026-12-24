import { describe, expect, it } from 'vitest';
import { dashboardProxyAllowed } from '../dev/local-https';
const id='06f64a44-2504-44f0-8dce-de052dcb1f43';
describe('dashboard proxy boundary', () => {
  it.each(['/api/watchlist', `/api/watchlist/${id}/latest-check`, `/api/watchlist/${id}/history?limit=6`, `/api/watchlist/${id}/events?limit=6`])('allows only exact required GET %s', path => {
    expect(dashboardProxyAllowed('GET', path)).toBe(true);
    for (const method of ['POST', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']) expect(dashboardProxyAllowed(method, path)).toBe(false);
  });
  it.each(['/api/watchlist?owner=other', `/api/watchlist/${id}`, `/api/watchlist/${id}/tracking`, `/api/watchlist/${id}/history?limit=100`, `/api/watchlist/${id}/events?limit=6&owner=other`, `/api/watchlist/${id}/latest-check/`, '/api/watchlist/%2e%2e/settings', '/api/notifications', '/api/settings', '//elsewhere.test/api/watchlist'])('does not proxy %s', path => {
    expect(dashboardProxyAllowed('GET', path)).toBe(false);
  });
});
