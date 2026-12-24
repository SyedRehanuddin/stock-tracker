import { describe, expect, it } from 'vitest';
import { watchlistResponse } from '../src/lib/dashboard-contracts';

const entry = (id: string, region: string) => ({ subscription_id: id, label: null, created_at: '2026-10-25T10:00:00Z',
  product: { namespace: 'amazon-in', product_id: 'B0GQTSHLLR', display_name: 'Amazon India · B0GQTSHLLR', simulated: false,
    context: { seller_id: null, condition: null, delivery_region: region } } });
describe('mixed owned provider watchlist', () => {
  it('retains separate PIN and GENERAL subscriptions instead of rejecting the owner collection', () => {
    const list = watchlistResponse({ capacity: 5, items: [entry('11111111-1111-4111-8111-111111111111', 'PIN:700001'), entry('22222222-2222-4222-8222-222222222222', 'GENERAL')] });
    expect(list.items.map(e => e.product.context.delivery_region)).toEqual(['PIN:700001', 'GENERAL']);
    expect(list.items.map(e => e.product.simulated)).toEqual([false, false]);
  });
  it.each(['GENERAL:700001', 'general', 'PIN:000000', 'PIN:700001 extra', '', '700001'])('continues to reject unsupported region %s', region => {
    expect(() => watchlistResponse({ capacity: 5, items: [entry('11111111-1111-4111-8111-111111111111', region)] })).toThrow();
  });
});
