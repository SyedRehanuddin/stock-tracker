const fail = (): never => { throw new Error('Unsupported local alert operation.'); };
const validId = (v:string) => /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(v);
const int = (v:number) => { if (!Number.isSafeInteger(v)||v<0) throw new Error('Invalid alert page.'); return v; };
const id = '[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}';
export const alertProxyPattern = '^/api/watchlist/' + id + '/streams/' + id + '/alert-(?:preferences|decisions)(?:\\?|$)';
export function alertPath(subscription: string, s: {stream_id:string;origin:'UNVERIFIED'|'OFFLINE_FIXTURE'}, kind: 'put' | 'alert-preferences' | 'alert-decisions', through?: number, after = 0): string {
 if (!validId(subscription) || !validId(s.stream_id) || !['OFFLINE_FIXTURE','UNVERIFIED'].includes(s.origin)) return fail();
 const base = `/api/watchlist/${subscription}/streams/${s.stream_id}/`;
 if (kind === 'put') { if (s.origin !== 'OFFLINE_FIXTURE') return fail(); return base + 'alert-preferences'; }
 const params = new URLSearchParams({ origin: s.origin });
 if (kind === 'alert-decisions') { params.set('limit','50'); params.set('after_sequence',String(int(after))); if (through !== undefined) { if (after > int(through)) return fail(); params.set('through_sequence',String(through)); } }
 else if (kind !== 'alert-preferences') return fail();
 return base + kind + '?' + params;
}
export function alertPathAllowed(method: string | undefined, path: string): boolean {
 if (path.length > 300 || path.includes('#')) return false;
 const match = new RegExp('^/api/watchlist/(' + id + ')/streams/(' + id + ')/(alert-preferences|alert-decisions)(?:\\?(.+))?$').exec(path);
 if (!match) return false;
 if (method === 'PUT') return match[3] === 'alert-preferences' && match[4] === undefined;
 if (method !== 'GET' || !match[4]) return false;
 try { const p = new URLSearchParams(match[4]); return alertPath(match[1],{stream_id:match[2],origin:p.get('origin')} as {stream_id:string;origin:'UNVERIFIED'|'OFFLINE_FIXTURE'},match[3] as 'alert-preferences'|'alert-decisions',p.has('through_sequence')?Number(p.get('through_sequence')):undefined,p.has('after_sequence')?Number(p.get('after_sequence')):0) === path; } catch { return false; }
}
