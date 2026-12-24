export { alertPath, alertPathAllowed, alertProxyPattern } from './alert-paths';
import { amountUnits, sameScope, type Money, type TrackingScope, money, scope, preview, int, uuid, date, obj } from './tracking-contracts';
export type PreferenceInput = { target_price: Money | null; restock_enabled: boolean };
export interface Preferences extends PreferenceInput { scope: TrackingScope; configured: boolean; baseline_sequence: number | null }
export interface Receipt extends PreferenceInput { revision: string; baseline_sequence: number }
export type DecisionKind = 'TARGET_PRICE' | 'RESTOCK' | 'ALREADY_MET' | 'NO_ALERT';
export interface Decision { id: string; kind: DecisionKind; triggering_sequence: number; previous_sequence: number | null; target_price: Money | null; created_at: string }
export interface Decisions { scope: TrackingScope; items: Decision[]; snapshot_sequence: number; next_sequence: number | null }
const fail = (): never => { throw new Error('Invalid offline alert contract.'); };
export function targetInput(enabled: boolean, amount: string, restock: boolean): PreferenceInput {
 if (typeof enabled !== 'boolean' || typeof restock !== 'boolean') return fail();
 if (enabled && (!/^(?:0|[1-9][0-9]{0,12})(?:\.[0-9]{1,6})?$/.test(amount) || amountUnits(amount) > 1000000000000000000n)) return fail();
 return { target_price: enabled ? { amount, currency: 'INR' } : null, restock_enabled: restock };
}
function base(v: unknown, expected: TrackingScope) { const r = preview(v), s = scope(r.scope); if (!sameScope(s,expected)) return fail(); return {r,s}; }
function settings(r: Record<string,unknown>): PreferenceInput {
 if (!Object.hasOwn(r,'target_price') || typeof r.restock_enabled !== 'boolean') return fail();
 return {target_price:money(r.target_price),restock_enabled:r.restock_enabled};
}
export function preferencesResponse(v: unknown, expected: TrackingScope): Preferences {
 const {r,s}=base(v,expected), value=settings(r);
 if (typeof r.configured !== 'boolean' || !Object.hasOwn(r,'baseline_sequence')) return fail();
 const baseline = r.baseline_sequence === null ? null : int(r.baseline_sequence);
 if (r.configured ? baseline === null : baseline !== null || value.target_price !== null || value.restock_enabled) return fail();
 return {...value,scope:s,configured:r.configured,baseline_sequence:baseline};
}
export function receiptResponse(v: unknown, subscription: string, expected: TrackingScope): Receipt {
 const r=preview(v);
 if (r.origin !== 'OFFLINE_FIXTURE' || r.delivery_allowed !== false || uuid(r.subscription_id).toLowerCase() !== subscription.toLowerCase() || uuid(r.stream_id) !== expected.stream_id || expected.origin !== 'OFFLINE_FIXTURE') return fail();
 return {...settings(r),revision:uuid(r.revision),baseline_sequence:int(r.baseline_sequence)};
}
export function decisionsResponse(v: unknown, expected: TrackingScope): Decisions {
 const {r,s}=base(v,expected), snapshot=int(r.snapshot_sequence);
 if (!Array.isArray(r.items) || r.items.length > 100 || expected.origin === 'UNVERIFIED' && r.items.length) return fail();
 const items=r.items.map((value): Decision => { const d=obj(value), kind=d.kind as DecisionKind, n=int(d.triggering_sequence,1), previous=d.previous_sequence === null ? null : int(d.previous_sequence,1), target=money(d.target_price);
  if (!['TARGET_PRICE','RESTOCK','ALREADY_MET','NO_ALERT'].includes(kind) || d.origin !== 'OFFLINE_FIXTURE' || d.delivery_allowed !== false || n > snapshot || previous !== null && previous !== n-1 || ['TARGET_PRICE','RESTOCK'].includes(kind) && previous === null || ['TARGET_PRICE','ALREADY_MET'].includes(kind) && target === null) return fail();
  return {id:uuid(d.id),kind,triggering_sequence:n,previous_sequence:previous,target_price:target,created_at:date(d.created_at)};
 });
 const next=r.next_sequence === null ? null : int(r.next_sequence,1);
 if (items.some((d,i)=>i>0 && d.triggering_sequence<=items[i-1].triggering_sequence) || new Set(items.map(d=>d.id)).size!==items.length || next !== null && (next!==items.at(-1)?.triggering_sequence || next>=snapshot)) return fail();
 return {scope:s,items,snapshot_sequence:snapshot,next_sequence:next};
}
export function mergeDecisions(a: Decisions,b: Decisions): Decisions {
 if (!sameScope(a.scope,b.scope) || a.snapshot_sequence!==b.snapshot_sequence || a.next_sequence===null || !b.items.length || b.items[0].triggering_sequence<=a.next_sequence || a.items.length+b.items.length>500 || b.items.some(d=>a.items.some(old=>old.id===d.id))) return fail();
 return {...b,items:[...a.items,...b.items]};
}

export function retryDeadline(errors: ({occurredAt:number;retryAfterSeconds?:number}|null)[]):number { return Math.max(0,...errors.map(e=>e?.retryAfterSeconds ? e.occurredAt+e.retryAfterSeconds*1000 : 0)); }
