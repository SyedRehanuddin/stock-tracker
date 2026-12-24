import { photoUrl, type Point, type Product } from '../lib/tracker';

/** Names, photos, prices and ratings were read from Amazon.in on 23 December 2026. Targets, PIN codes and the price history are samples. */
export const demoDate = '23 December 2026';
const checked = '2026-12-23T16:15:00Z';
const base = { available: true, checked_at: checked, failed_checks: 0, paused: false, share: null };
type Step = [daysAgo: number, price: number];
const samples: { product: Omit<Product, 'lowest' | 'highest' | 'url' | 'id'> & { id: string }; steps: Step[] }[] = [
  { product: { ...base, id: 'earbuds', asin: 'B0GQTSHLLR', name: 'OnePlus Nord Buds 4 Pro', image_url: photoUrl('https://m.media-amazon.com/images/I/51LRQwB1VhL._SL1500_.jpg'), price: 4599, list_price: 4999, rating: 4.2, ratings_count: 3227, pin: '110001', target: 4399 },
    steps: [[59, 4999], [50, 4799], [42, 4999], [33, 4499], [28, 4299], [22, 4499], [15, 4799], [7, 4599]] },
  { product: { ...base, id: 'keyboard', asin: 'B0G2GMN6Y6', name: 'EvoFox Katana S Mini', image_url: photoUrl('https://m.media-amazon.com/images/I/61wdrz1rzKL._SL1500_.jpg'), price: 1599, list_price: 2999, rating: 4.3, ratings_count: 768, pin: '110001', target: 1649 },
    steps: [[59, 1699], [51, 1799], [39, 1599], [31, 1499], [25, 1699], [13, 1599]] },
  { product: { ...base, id: 'memory', asin: 'B0D4NLSP87', name: 'Patriot Viper Venom DDR5 32GB', image_url: photoUrl('https://m.media-amazon.com/images/I/610Hy5HZ00L._SL1200_.jpg'), price: 51599, list_price: 150000, rating: 4.3, ratings_count: 830, pin: null, target: 46999 },
    steps: [[59, 48499], [52, 48999], [44, 50499], [35, 52999], [26, 52499], [18, 50999], [9, 51599]] },
];
export const demoProducts: Product[] = samples.map(({ product, steps }) => ({
  ...product, url: 'https://www.amazon.in/dp/' + product.asin,
  lowest: Math.min(...steps.map(step => step[1])), highest: Math.max(...steps.map(step => step[1])),
}));
/** Four checks a day for 60 days, ending at the real price. */
export function demoHistory(id: string): Point[] {
  const steps = samples.find(sample => sample.product.id === id)?.steps ?? [];
  return Array.from({ length: 60 * 4 }, (_, index) => {
    const daysAgo = 59 - Math.floor(index / 4);
    const price = steps.filter(step => step[0] >= daysAgo).at(-1)?.[1] ?? null;
    return { checked_at: new Date(Date.parse(checked) - (60 * 4 - 1 - index) * 6 * 3_600_000).toISOString(), price, available: true };
  });
}
/** The home page starts from other sample targets. */
export const homeProducts: Product[] = demoProducts.map((item, index) => ({ ...item, target: [4099, 1399, 46999][index] }));
