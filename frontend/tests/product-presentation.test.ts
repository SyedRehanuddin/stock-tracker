import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { discountPercent, metadataPresentation, receiptAge } from '../src/lib/product-presentation';
import { ProductMetadataFields, ProductImageFallback } from '../src/components/ProductMetadata';
import type { Latest, Money } from '../src/lib/tracking-contracts';

const inr = (amount: string): Money => ({ amount, currency: 'INR' });
const latest: Latest = {
  observation_id: '11111111-1111-4111-8111-111111111111', sequence: 1,
  availability: 'AVAILABLE', price: inr('4013'), current_price: inr('4013'),
  check_started_at: '2026-10-25T10:00:00Z', check_completed_at: '2026-10-25T10:00:02Z',
  observed_at: '2026-10-25T10:00:01Z', gap_reason: null,
  reference_price: inr('4999'), reference_price_kind: 'MRP', discount_percentage: '19.72',
  image_url: 'https://m.media-amazon.com/images/I/fictional-example.jpg', rating: '4.200000',
  ratings_count: 2313, delivery_evidence_matches_pin: true,
};

describe('exact comparable INR discount', () => {
  it.each([
    ['4013', '4999', '19.72'], ['4299', '4999', '14.00'], ['0', '10', '100.00'],
    ['1', '1', '0.00'], ['1.000001', '2.000002', '50.00'],
    ['999999999999.999999', '1000000000000', '0.00'],
    ['0.66665', '1', '33.34'], ['0.66675', '1', '33.32'],
  ])('%s against %s is %s percent (half-even)', (current, reference, expected) => {
    expect(discountPercent(inr(current), inr(reference), 'MRP')).toBe(expected);
  });
  it.each(['-1', 'NaN', 'Infinity', '1e2', '01', '1.0000001', '1000000000001'])('rejects invalid exact amount %s', value => {
    expect(discountPercent(inr(value), inr('4999'), 'MRP')).toBeNull();
  });
  it('requires positive, comparable, same-currency reference with explicit kind', () => {
    for (const reference of ['0', '4000']) expect(discountPercent(inr('4299'), inr(reference), 'MRP')).toBeNull();
    expect(discountPercent(null, inr('4999'), 'MRP')).toBeNull();
    expect(discountPercent(inr('4299'), null, 'MRP')).toBeNull();
    expect(discountPercent(inr('4299'), inr('4999'), null)).toBeNull();
    expect(discountPercent(inr('4299'), { amount: '4999', currency: 'USD' } as unknown as Money, 'MRP')).toBeNull();
  });
  it('rejects numeric rather than exact string prices without coercion', () => {
    expect(discountPercent({ amount: 4299, currency: 'INR' } as unknown as Money, inr('4999'), 'MRP')).toBeNull();
  });
});

describe('metadata use follows evidence permissions', () => {
  it('shows only synthetic optional fields in an explicitly offline fixture', () => {
    const view = metadataPresentation('OFFLINE_FIXTURE', latest);
    expect(view).toMatchObject({ state: 'FICTIONAL', reference: inr('4999'), referenceKind: 'MRP', discount: '19.72', rating: '4.2', ratingsCount: 2313 });
    expect(JSON.stringify(view)).not.toContain('https:');
  });
  it.each(['NATIVE_HTTPS', 'UNVERIFIED'] as const)('withholds optional source content for %s', origin => {
    expect(metadataPresentation(origin, latest)).toEqual({ state: 'WITHHELD', reference: null, referenceKind: null, discount: null, rating: null, ratingsCount: null });
  });
  it('missing and UNKNOWN evidence cannot leak old metadata', () => {
    expect(metadataPresentation('OFFLINE_FIXTURE', null).reference).toBeNull();
    const unknown = { ...latest, availability: 'UNKNOWN', gap_reason: 'UNKNOWN', price: null, current_price: null } as Latest;
    expect(metadataPresentation('OFFLINE_FIXTURE', unknown).rating).toBeNull();
    expect(metadataPresentation('OFFLINE_FIXTURE', unknown).reference).toBeNull();
  });
  it('never trusts provider discount strings or historical maximum values', () => {
    expect(metadataPresentation('OFFLINE_FIXTURE', { ...latest, discount_percentage: '99' }).discount).toBe('19.72');
    expect(metadataPresentation('OFFLINE_FIXTURE', { ...latest, reference_price: null, reference_price_kind: null }).discount).toBeNull();
  });
  it('does not convert zero ratings to written reviews or invent a score', () => {
    expect(metadataPresentation('OFFLINE_FIXTURE', { ...latest, rating: null, ratings_count: 0 })).toMatchObject({ rating: null, ratingsCount: 0 });
    expect(metadataPresentation('OFFLINE_FIXTURE', { ...latest, ratings_count: 0 })).toMatchObject({ rating: null, ratingsCount: null });
  });
  it('renders explicit missing metadata, permission and written-review states without image requests', () => {
    const markup = renderToStaticMarkup(createElement(ProductMetadataFields, { view: metadataPresentation('NATIVE_HTTPS', latest) }));
    expect(markup).toContain('Reference price'); expect(markup).toContain('Not available for display');
    expect(markup).toContain('Written reviews'); expect(markup).not.toContain('2313');
    const image = renderToStaticMarkup(createElement(ProductImageFallback, {}));
    expect(image).toContain('Photo unavailable'); expect(image).not.toContain('<img'); expect(image).not.toContain('https:');
  });
  it('renders synthetic ratings accurately with the correct count label', () => {
    const markup = renderToStaticMarkup(createElement(ProductMetadataFields, { view: metadataPresentation('OFFLINE_FIXTURE', latest) }));
    expect(markup).toContain('4.2 / 5'); expect(markup).toContain('2,313 ratings');
    expect(markup).toContain('19.72%'); expect(markup).toContain('Synthetic metadata');
    expect(markup).not.toContain('2,313 reviews');
  });
});

describe('receipt age is not source freshness', () => {
  const received = '2026-10-25T10:00:00Z';
  it.each([[30_000, 'less than a minute'], [60_000, '1 minute'], [3_600_000, '1 hour'], [172_800_000, '2 days']])('labels age after %s milliseconds', (elapsed, text) => {
    expect(receiptAge(received, Date.parse(received) + Number(elapsed))).toContain(text);
  });
  it('rejects unavailable, malformed or future time as evidence of freshness', () => {
    expect(receiptAge(null, 0)).toBe('No saved receipt');
    expect(receiptAge('invalid', 0)).toBe('Receipt time unavailable');
    expect(receiptAge(received, Date.parse(received) - 1)).toBe('Receipt is ahead of this device clock');
  });
});
