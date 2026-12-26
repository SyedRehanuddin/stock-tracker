import { photoUrl, type Details, type GoodPrice, type Point, type Product, type Update } from '../lib/tracker';
import { demoHistory, demoProducts } from './demo-data';

/** Read from Amazon.in on 24 December 2026 and shortened. The price answers and the changes come from the sample history. */
const photos = (names: string) => names.split(' ').map(name => photoUrl(`https://m.media-amazon.com/images/I/${name}._SL1500_.jpg`)!);
type Facts = Omit<Details, 'checked_at' | 'good_price' | 'more' | 'about' | 'chosen' | 'size_unknown' | 'source'>;
const facts: Record<string, Facts> = {
  headphones: {
    photos: photos('61O3iMlnJIL 51A17cIdhKL 81+4fB1ehJL 61VUD9Zh9sL 81kCCjRFZTL 81q1SrpG1PL 81zk7HFkz7L'),
    features: ['Noise cancellation with two processors and eight microphones', 'Calls with four microphones and AI noise reduction', 'Up to 30 hours with noise cancellation, 40 hours without'],
    specs: [],
    stars: [1235, 353, 882, 2647, 12531], bought: 200, rank: { place: 39, name: 'Over-Ear Headphones' }, seller: 'Clicktech Retail Private Ltd', sellers: 3, delivery: ['FREE delivery'],
    options: [{ asin: 'B09XSDMT4F', name: 'Silver' }, { asin: 'B0BZP2H373', name: 'Midnight Blue' }, { asin: 'B09XS7JWHH', name: 'Black' }, { asin: 'B0DGL6R3SX', name: 'Smoky Pink' }],
  },
  lego: {
    photos: photos('81ajv5zIjfL 818NNAMT7cL 81rpdqWmsYL 61LmxIorZCL 81yFvCufmdL 81zz5b2R9PL 811Lgzwf9AL'),
    features: ['The 2024 Ferrari Formula 1 car to build, race and display', 'A driver in a Ferrari outfit with a winged helmet', 'Rear wing, halo bar, sponsor stickers and wider rear tyres', 'For ages 10 and up'],
    specs: [],
    stars: [771, 257, 1029, 2314, 21344], bought: 2000, rank: { place: 1, name: 'Toy Building Sets' }, seller: 'Kay Kay Overseas Corporation Store', sellers: 15, delivery: ['FREE delivery'],
    options: [{ asin: 'B0DHSBBV6R', name: 'Ferrari' }, { asin: 'B0DHS9Y433', name: 'Mercedes' }, { asin: 'B0DHSFBRPB', name: 'Oracle Red Bull' }, { asin: 'B0DHS9Y192', name: 'McLaren' }, { asin: 'B0DHSDWPP2', name: 'Aston Martin' }],
  },
  watch: {
    photos: photos('61ybeKQto8L 51MqeOhdLXL 51gzzWA5ToL 61MWAunga8L 51SSP7ZxmEL 515des1V93L'),
    features: [],
    specs: [['Case diameter', '32 Millimetres'], ['Band material type', 'Stainless Steel'], ['Band colour', 'Metallic'], ['Watch movement type', 'Quartz'], ['Item Weight', '48 g'], ['Batteries', '1 Lithium Metal battery, included'], ['Warranty type', 'Limited'], ['Country of Origin', 'China']],
    stars: [3625, 604, 3625, 9667, 42895], bought: 7000, rank: { place: 2, name: "Men's Wrist Watches" }, seller: 'VRP Telematics', sellers: 1, delivery: ['FREE delivery'],
    options: [],
  },
  speaker: {
    photos: photos('711IzMtlmkL 71qcmVFp-iL 712pZre+xKL 91xaR6hhe3L 91KLbNK9ppL 91u8BIzloSL 71++6VMLQ8L'),
    features: ['Up to 7 hours of music, and 2 more with Playtime Boost', 'IP67 waterproof and dustproof, for the pool or the beach', 'Two of them play together in stereo', 'Sound settings in the JBL Portable app'],
    specs: [['Brand', 'JBL'], ['Speaker Maximum Output Power', '4.2 Watts'], ['Connectivity Technology', 'Bluetooth'], ['Audio Output Mode', 'Stereo']],
    stars: [1163, 465, 1163, 3955, 16518], bought: 300, rank: { place: 15, name: 'Bluetooth Speakers' }, seller: 'Clicktech Retail Private Ltd', sellers: 1, delivery: ['FREE delivery'],
    options: [{ asin: 'B0CX5B4N1N', name: 'Blue' }, { asin: 'B0CX5C6WP3', name: 'Black' }, { asin: 'B0CX5BN16V', name: 'Red' }, { asin: 'B0CX5F5QXQ', name: 'Purple' }, { asin: 'B0D44NXP4D', name: 'Sand' }, { asin: 'B0CX5BL4R1', name: 'Squad' }],
  },
  keyboard: {
    photos: photos('61wdrz1rzKL 619XfA7W5BL 714RSmNeBUL 71INP0sXcfL 61nNLFJWCHL 71HV521aUZL 616OLQ78UgL'),
    features: ['Red switches that can be swapped without soldering', '1000 Hz polling rate and anti-ghosting on every key', '60% layout with 68 keys, 484 g', 'Rainbow backlight with 18 effects', 'Media and screenshot shortcuts on the Fn keys'],
    specs: [['Brand', 'EvoFox'], ['Compatible Devices', 'Windows'], ['Connectivity Technology', 'Wired'], ['Keyboard Description', 'Mechanical'], ['Recommended Uses For Product', 'Gaming']],
    stars: [54, 15, 54, 170, 478], bought: 400, rank: { place: 6, name: 'Gaming Keyboards' }, seller: 'Kay Kay Overseas Corporation Store', sellers: 1, delivery: ['FREE delivery'],
    options: [{ asin: 'B0G2GKKDB7', name: 'White' }, { asin: 'B0G2GMN6Y6', name: 'Black' }],
  },
};
/** The server's rule (insight.py) for a history that has a price on every day. */
function judge(id: string): GoodPrice {
  const product = demoProducts.find(item => item.id === id)!, points = demoHistory(id).map(point => point.price!), price = product.price!;
  const daily = points.filter((_, index) => index % 4 === 3).sort((a, b) => a - b), middle = daily.length / 2, usual = (daily[Math.floor(middle)] + daily[Math.ceil(middle) - 1]) / 2;
  const reached = daily[Math.max(2, Math.ceil(daily.length / 10)) - 1], fair = reached <= price * 0.97 ? reached : null;
  const lowest = Math.min(...points), highest = Math.max(...points);
  return { kind: price < usual * 0.97 ? price <= lowest ? 'lowest' : 'low' : price > usual * 1.03 ? 'high' : 'usual', days: daily.length, days_needed: 14, usual, lowest, highest, list_price_seen: highest >= product.list_price!, target: fair, target_days: fair === null ? null : daily.filter(value => value <= fair).length };
}
export const demoDetails = (id: string): Details => ({ ...facts[id], more: null, about: null, chosen: [], size_unknown: false, source: demoProducts.find(item => item.id === id)!.asin, checked_at: demoProducts[0].checked_at, good_price: judge(id) });
/** What changed in the saved prices. The alerts are examples, so they are only shown with the sample history. */
export function demoUpdates(watched: Product[], history: (id: string) => Point[] = demoHistory, alerts = true): Update[] {
  const empty = { seller_before: null, seller: null, text: null, shop: null, status: null, before: null, after: null, by: [] };
  return watched.flatMap(({ id, name, target }) => history(id).flatMap((point, index, all): Update[] => {
    const before = all[index - 1]?.price ?? null, row = { ...empty, at: point.checked_at, product_id: id, name };
    if (index === 0 || before === point.price) return [];
    if (point.price === null) return [{ ...row, kind: 'sold-out' }];
    if (before === null) return [{ ...row, kind: 'back', after: point.price }];
    const change: Update = { ...row, kind: 'price', before, after: point.price };
    return alerts && target !== null && point.price <= target && before > target ? [change, { ...row, kind: 'alert', text: 'At or below your target price', status: 'sent', by: ['telegram'] }] : [change];
  })).sort((a, b) => b.at.localeCompare(a.at));
}
