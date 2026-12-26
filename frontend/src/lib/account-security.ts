export type AccountSecurityAction =
  | { kind: 'revoke'; sessionId: string; current: boolean }
  | { kind: 'logout-all'; current_password: string }
  | { kind: 'change-password'; current_password: string; new_password: string }
  | { kind: 'delete-account'; current_password: string; confirmation: 'DELETE' };
export interface AccountSession {
  id: string;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  current: boolean;
  status: 'ACTIVE' | 'EXPIRED' | 'REVOKED';
}
export interface SessionPage { items: AccountSession[]; next_cursor: string | null }
const uuid = '[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}';
const validId = (value: unknown): value is string => typeof value === 'string' && new RegExp('^' + uuid + '$').test(value);
const record = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === 'object' && !Array.isArray(value);
const invalid = () => new Error('Invalid account security contract');
export const accountSecurityProxyPattern = '^/api/auth/(?:sessions(?:\\?limit=20(?:&cursor=' + uuid + ')?|/' + uuid + ')?|logout-all|change-password|delete-account)$';
export function accountSecurityPathAllowed(method: string | undefined, path: string): boolean {
  if (method === 'GET') return new RegExp('^/api/auth/sessions(?:\\?limit=20(?:&cursor=' + uuid + ')?)?$').test(path);
  if (method === 'DELETE') return new RegExp('^/api/auth/sessions/' + uuid + '$').test(path);
  return method === 'POST' && ['/api/auth/logout-all', '/api/auth/change-password', '/api/auth/delete-account'].includes(path);
}
export function accountSessionsPath(cursor?: string | null): string {
  if (cursor !== undefined && cursor !== null && !validId(cursor)) throw invalid();
  return '/api/auth/sessions?limit=20' + (cursor ? '&cursor=' + cursor : '');
}
/** Characters in a new password. The server says the same number (backend/app/auth/schemas.py). */
export const LEAST = 10;
const password = (value: unknown, strong = false): value is string => typeof value === 'string' && Array.from(value).length >= (strong ? LEAST : 1) && Array.from(value).length <= 128 && !Array.from(value).some(character => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127) && !/[\uD800-\uDFFF]/u.test(value) && (!strong || !!value.trim());
export function accountSecurityRequest(action: AccountSecurityAction): { method: 'POST' | 'DELETE'; path: string; body: Record<string, string> } {
  if (!record(action)) throw invalid();
  const keys = Object.keys(action).sort().join(',');
  if (action.kind === 'revoke') {
    if (keys !== 'current,kind,sessionId' || !validId(action.sessionId) || typeof action.current !== 'boolean') throw invalid();
    return { method: 'DELETE', path: '/api/auth/sessions/' + action.sessionId, body: {} };
  }
  if (!password(action.current_password)) throw invalid();
  if (action.kind === 'logout-all' && keys === 'current_password,kind') return { method: 'POST', path: '/api/auth/logout-all', body: { current_password: action.current_password } };
  if (action.kind === 'change-password' && keys === 'current_password,kind,new_password' && password(action.new_password, true) && action.new_password !== action.current_password) return { method: 'POST', path: '/api/auth/change-password', body: { current_password: action.current_password, new_password: action.new_password } };
  if (action.kind === 'delete-account' && keys === 'confirmation,current_password,kind' && action.confirmation === 'DELETE') return { method: 'POST', path: '/api/auth/delete-account', body: { current_password: action.current_password, confirmation: 'DELETE' } };
  throw invalid();
}
const timestamp = (value: unknown): value is string => typeof value === 'string' && value.length <= 40 && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));
export function sessionPageResponse(value: unknown): SessionPage {
  if (!record(value) || !Array.isArray(value.items) || value.items.length > 20 || value.next_cursor !== null && !validId(value.next_cursor)) throw invalid();
  const ids = new Set<string>();
  let current = 0;
  const items = value.items.map((row): AccountSession => {
    if (!record(row) || !validId(row.id) || !timestamp(row.created_at) || !timestamp(row.expires_at) || row.revoked_at !== null && !timestamp(row.revoked_at) || typeof row.current !== 'boolean' || !['ACTIVE', 'EXPIRED', 'REVOKED'].includes(String(row.status))) throw invalid();
    if (ids.has(row.id.toLowerCase()) || Date.parse(row.expires_at) <= Date.parse(row.created_at) || (row.status === 'REVOKED') !== (row.revoked_at !== null) || row.revoked_at !== null && Date.parse(row.revoked_at) < Date.parse(row.created_at) || row.current && (row.status !== 'ACTIVE' || ++current > 1)) throw invalid();
    ids.add(row.id.toLowerCase());
    return { id: row.id, created_at: row.created_at, expires_at: row.expires_at, revoked_at: row.revoked_at, current: row.current, status: row.status as AccountSession['status'] };
  });
  if (value.next_cursor !== null && (items.length !== 20 || value.next_cursor !== items.at(-1)?.id)) throw invalid();
  return { items, next_cursor: value.next_cursor };
}
/** Both declared and streamed bytes are bounded before JSON reaches state. */
export async function boundedAccountSecurityJson(response: Response, max = 32 * 1024): Promise<unknown> {
  const length = response.headers.get('content-length');
  if (length !== null && (!/^\d+$/.test(length) || Number(length) > max)) { await response.body?.cancel(); throw invalid(); }
  if (!response.body) throw invalid();
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > max) { await reader.cancel(); throw invalid(); }
      chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
  } finally { reader.releaseLock(); }
}
