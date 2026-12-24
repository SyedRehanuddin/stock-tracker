import { describe, expect, it } from 'vitest';
import { filterEntries, parseRoute } from '../src/lib/model';

const entries = [
  { label: 'Desk mouse', product: { display_name: '[SIMULATED] Orbit Gaming Mouse' }, latest: { availability: 'AVAILABLE' } },
  { label: 'Typing setup', product: { display_name: '[SIMULATED] Nebula Gaming Keyboard' }, latest: { availability: 'UNKNOWN' } },
];

describe('watchlist filtering', () => {
  it('matches a trimmed case-insensitive product query without including unrelated rows', () => {
    expect(filterEntries(entries, '  KEYBOARD ', 'ALL').map(e => e.label)).toEqual(['Typing setup']);
  });
  it('combines status and personal-label filters', () => {
    expect(filterEntries(entries, 'desk', 'UNKNOWN')).toEqual([]);
    expect(filterEntries(entries, 'desk', 'AVAILABLE').map(e => e.label)).toEqual(['Desk mouse']);
  });
});

describe('frontend routes', () => {
  it.each([
    ['', { page: 'dashboard' }],
    ['#/watchlist', { page: 'watchlist' }],
    ['#/watchlist/demo-id/history', { page: 'product', id: 'demo-id', tab: 'history' }],
    ['#/watchlist/demo-id/events', { page: 'product', id: 'demo-id', tab: 'events' }],
    ['#/register', { page: 'register' }],
    ['#/account', { page: 'account' }],
    ['#/dashboard', { page: 'personal-dashboard' }],
    ['#/dashboard?owner=other', { page: 'not-found' }],
    ['#/app', { page: 'account' }],
    ['#/account?next=https://elsewhere.test', { page: 'not-found' }],
    ['#/unknown', { page: 'not-found' }],
    ['#/watchlist/%ZZ/history', { page: 'not-found' }],
    ['#/watchlist/a/extra/path', { page: 'not-found' }],
  ])('routes %s without treating malformed paths as valid objects', (hash, expected) => {
    expect(parseRoute(hash)).toEqual(expected);
  });
});

it.each(['#toString', '#constructor', '#__proto__'])('rejects inherited property names: %s', hash => {
  expect(parseRoute(hash)).toEqual({ page: 'not-found' });
});
