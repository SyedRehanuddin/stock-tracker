import { photoUrl, type Details, type GoodPrice, type Product, type Update } from '../lib/tracker';
import { demoHistory, demoProducts } from './demo-data';

/** Read from Amazon.in on 23 December 2026 and shortened. The price answers and the changes come from the sample history. */
const photos = (names: string) => names.split(' ').map(name => photoUrl(`https://m.media-amazon.com/images/I/${name}._SL1500_.jpg`)!);
type Facts = Omit<Details, 'checked_at' | 'good_price'>;
const facts: Record<string, Facts> = {
  earbuds: {
    photos: photos('51LRQwB1VhL 51jcu7LAPRL 51+VDTaf2yL 514yUqadrGL 51bYwOmuBLL 51SFdllukpL 71S3nEfMkfL'),
    features: ['Noise cancellation up to 55 dB', 'Adapts the noise cancellation to your ear and to the place you are in', '12 mm titanium-coated drivers', 'Hi-Res Audio with LHDC 5.0, up to 96 kHz and 24 bit'],
    specs: [['Model Number', 'E518A'], ['Box Contents', 'Cable, Eartip, User Manual'], ['Country of Origin', 'India'], ['Warranty Description', '1 Year'], ['Headphones Ear Placement', 'In Ear'], ['Control Type', 'Touch Control'], ['Battery Charge Time', '90 Minutes'], ['Audio Driver Size', '12 Millimetres'], ['Built In Microphone', 'Yes'], ['Water Resistance Level', 'Water Resistant'], ['Bluetooth Version', '6.0'], ['Hardware Interface', 'USB Type C']],
    stars: [323, 65, 194, 613, 2033], bought: 6000, rank: { place: 21, name: 'In-Ear Headphones' }, seller: 'Cocoblu Retail', sellers: 1, delivery: ['FREE delivery'],
    options: [{ asin: 'B0GQTNXDYM', name: 'Radiant Gray' }, { asin: 'B0GQTSHLLR', name: 'Raven Black' }],
  },
  keyboard: {
    photos: photos('61wdrz1rzKL 619XfA7W5BL 714RSmNeBUL 71INP0sXcfL 61nNLFJWCHL 71HV521aUZL 616OLQ78UgL'),
    features: ['Red switches that can be swapped without soldering', '1000 Hz polling rate and anti-ghosting on every key', '60% layout with 68 keys, 484 g', 'Rainbow backlight with 18 effects', 'Media and screenshot shortcuts on the Fn keys'],
    specs: [['Brand', 'EvoFox'], ['Compatible Devices', 'Windows'], ['Connectivity Technology', 'Wired'], ['Keyboard Description', 'Mechanical'], ['Recommended Uses For Product', 'Gaming']],
    stars: [54, 15, 46, 177, 476], bought: 400, rank: { place: 6, name: 'Gaming Keyboards' }, seller: 'Kay Kay Overseas Corporation Store', sellers: 1, delivery: ['FREE delivery'],
    options: [{ asin: 'B0G2GKKDB7', name: 'White' }, { asin: 'B0G2GMN6Y6', name: 'Black' }],
  },
  memory: {
    photos: photos('610Hy5HZ00L 51FMzuy1kBL 51ymqA12G2L 516gMXiRCFL'),
    features: ['32 GB as two sticks of 16 GB, 6000 MHz', 'Tested timings 30 40 40 76', 'XMP 3.0 and EXPO overclocking'],
    specs: [['Memory Generation', 'DDR5'], ['Memory Speed', '6000 MHz'], ['Voltage', '1.35 Volts'], ['Form Factor', 'DIMM'], ['Number Of Pins', '288'], ['Country of Origin', 'Taiwan'], ['Item Weight', '104 g'], ['Manufacturer Part Number', 'PVV532G600C30K'], ['Warranty Description', '2 year']],
    stars: [91, 17, 17, 83, 623], bought: 50, rank: { place: 26, name: 'Memory' }, seller: 'Official Patriot Memory Store', sellers: 5, delivery: ['FREE delivery'],
    options: [{ asin: 'B0D4NLSP87', name: '32GB (2 x 16GB) 6000 MT/s CL30 DDR5 Kit' }, { asin: 'B09XY6KX8P', name: '32GB (2 x 16GB) 6000 MT/s CL36 DDR5 Kit' }, { asin: 'B0DKQ6VH85', name: '16GB (1 x 16GB) 6000 MT/s CL30 DDR5' }, { asin: 'B0D4NLY7ZY', name: '64GB (2 x 32GB) 6000 MT/s CL30 DDR5 Kit' }],
  },
};
/** The server's rule (insight.py) for a history that has a price on every day. */
function judge(id: string): GoodPrice {
  const product = demoProducts.find(item => item.id === id)!, points = demoHistory(id).map(point => point.price!), price = product.price!;
  const daily = points.filter((_, index) => index % 4 === 3).sort((a, b) => a - b), middle = daily.length / 2, usual = (daily[Math.floor(middle)] + daily[Math.ceil(middle) - 1]) / 2;
  const lowest = Math.min(...points), highest = Math.max(...points);
  return { kind: price < usual * 0.97 ? price <= lowest ? 'lowest' : 'low' : price > usual * 1.03 ? 'high' : 'usual', days: daily.length, days_needed: 14, usual, lowest, highest, list_price_seen: highest >= product.list_price! };
}
export const demoDetails = (id: string): Details => ({ ...facts[id], checked_at: demoProducts[0].checked_at, good_price: judge(id) });
export function demoUpdates(watched: Product[]): Update[] {
  const empty = { seller_before: null, seller: null, text: null, status: null, before: null, after: null, by: [] };
  return watched.flatMap(({ id, name, target }) => demoHistory(id).flatMap((point, index, all): Update[] => {
    const before = all[index - 1]?.price ?? point.price, row = { ...empty, at: point.checked_at, product_id: id, name };
    if (before === point.price) return [];
    const change: Update = { ...row, kind: 'price', before, after: point.price };
    return target !== null && point.price! <= target && before! > target ? [change, { ...row, kind: 'alert', text: 'At or below your target price', status: 'sent', by: ['telegram'] }] : [change];
  })).sort((a, b) => b.at.localeCompare(a.at));
}
