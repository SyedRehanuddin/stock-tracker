import { describe, expect, it } from 'vitest';
import { accountSecurityPathAllowed, accountSecurityProxyPattern, accountSecurityRequest, sessionPageResponse } from '../src/lib/account-security';

const id = '06f64a44-2504-44f0-8dce-de052dcb1f43';
const row = { id, created_at: '2026-10-19T10:00:00Z', expires_at: '2026-11-19T10:00:00Z', revoked_at: null, current: true, status: 'ACTIVE' };
describe('account method and path boundary', () => {
  it.each([
    ['GET', '/api/auth/sessions', true],
    ['GET', '/api/auth/sessions?limit=20', true],
    ['GET', '/api/auth/sessions?limit=20&cursor=' + id, true],
    ['DELETE', '/api/auth/sessions/' + id, true],
    ['POST', '/api/auth/logout-all', true], ['POST', '/api/auth/change-password', true], ['POST', '/api/auth/delete-account', true],
    ['GET', '/api/auth/logout-all', false], ['POST', '/api/auth/sessions/' + id, false],
    ['DELETE', '/api/auth/sessions/' + id + '?owner=other', false],
    ['GET', '/api/auth/sessions?limit=100', false], ['GET', '/api/auth/sessions?limit=20&limit=20', false],
    ['GET', '/api/auth/sessions?limit=20&cursor=' + id + '&owner=other', false],
    ['POST', '/api/auth/change-password/extra', false], ['POST', '/api/auth/delete-account?confirmed=true', false],
    ['GET', '/api/auth/sessions?cursor=' + id + '&limit=20', false], ['GET', '/api/auth/sessions?limit=20&cursor=%30' + id.slice(1), false],
  ])('accepts only an exact supported operation %s %s', (method, path, allowed) => {
    expect(accountSecurityPathAllowed(method, path)).toBe(allowed);
    if (allowed) expect(new RegExp(accountSecurityProxyPattern).test(path)).toBe(true);
  });
});
describe('account contracts', () => {
  it.each([
    { ...row, id: 'not-a-uuid' }, { ...row, current: 'yes' }, { ...row, status: 'UNKNOWN' },
    { ...row, expires_at: row.created_at }, { ...row, status: 'REVOKED' },
    { ...row, revoked_at: '2026-10-18T10:00:00Z', status: 'REVOKED', current: false },
    { ...row, status: 'EXPIRED' }, { ...row, created_at: 'yesterday' },
  ])('rejects malformed or inconsistent session DTOs', item => {
    expect(() => sessionPageResponse({ items: [item], next_cursor: null })).toThrow();
  });
  it('rejects duplicate rows, oversized pages, and nonterminal pagination cursors', () => {
    for (const value of [{ items: [row, row], next_cursor: null }, { items: Array(21).fill(row), next_cursor: null }, { items: [], next_cursor: id }, { items: [row], next_cursor: id }]) expect(() => sessionPageResponse(value)).toThrow();
  });
  it.each(['', 'x'.repeat(129), 'control\npassword', '\ud800'])('rejects invalid current passwords', current_password => {
    expect(() => accountSecurityRequest({ kind: 'logout-all', current_password })).toThrow();
  });
  it('preserves supplementary characters and exact spaces in a password change', () => {
    expect(accountSecurityRequest({ kind: 'change-password', current_password: ' old ', new_password: '😀'.repeat(15) })).toEqual({ method: 'POST', path: '/api/auth/change-password', body: { current_password: ' old ', new_password: '😀'.repeat(15) } });
  });
});
