/** Takes the white studio background off a product photo, in the browser, and keeps the product's own colours. */
export interface Pixels { data: Uint8ClampedArray; width: number; height: number }
const LIGHT = 248, SHADOW = 120, GREY = 18, SOFT = 6;

/**
 * Clears white that is connected to the edge of the picture. Grey is followed only while it changes gently, as a
 * shadow does and the edge of a product does not, so a silver part at the edge of a product stays. Grey stays as a soft shadow.
 * Returns the box around what is left, or null when the photo has no plain background to remove, or when the
 * clearing went into the product itself: a pale product on white cannot be told apart from its background safely.
 */
export function cutOut({ data, width, height }: Pixels): { x: number; y: number; width: number; height: number } | null {
  const total = width * height, cleared = new Uint8Array(total), queue = new Int32Array(total);
  let head = 0, tail = 0, edge = 0, white = 0;
  const low = (i: number) => Math.min(data[i * 4], data[i * 4 + 1], data[i * 4 + 2]), high = (i: number) => Math.max(data[i * 4], data[i * 4 + 1], data[i * 4 + 2]);
  const visit = (i: number, from = 255) => {
    if (cleared[i]) return;
    const min = low(i);
    if (high(i) - min > GREY || min < SHADOW || min < LIGHT && Math.abs(from - min) > SOFT) return;
    cleared[i] = 1; queue[tail++] = i;
  };
  const border = (i: number) => { edge++; if (low(i) >= 245) white++; visit(i); };
  for (let x = 0; x < width; x++) { border(x); border(total - 1 - x); }
  for (let y = 0; y < height; y++) { border(y * width); border(y * width + width - 1); }
  if (white < edge * 0.6) return null;
  while (head < tail) {
    const i = queue[head++], x = i % width, from = low(i);
    if (x > 0) visit(i - 1, from);
    if (x < width - 1) visit(i + 1, from);
    if (i >= width) visit(i - width, from);
    if (i < total - width) visit(i + width, from);
  }
  if (tail > total * 0.97 || wentInside(cleared, low, width, height)) return null;
  // White that was mixed into a pixel becomes transparency, so no pale rim is left around the product.
  const unmix = (i: number) => {
    const alpha = 1 - low(i) / 255, at = i * 4;
    if (alpha < 0.02) { data[at + 3] = 0; return; }
    for (let c = 0; c < 3; c++) data[at + c] = Math.max(0, (data[at + c] - 255 * (1 - alpha)) / alpha);
    data[at + 3] = Math.round(alpha * 255);
  };
  const rim: number[] = [];
  let left = width, right = 0, top = height, bottom = 0;
  for (let i = 0; i < total; i++) {
    if (cleared[i] && low(i) > 238) continue;
    const x = i % width, y = (i - x) / width;
    if (x < left) left = x;
    if (x > right) right = x;
    if (y < top) top = y;
    if (y > bottom) bottom = y;
    if (cleared[i]) continue;
    if (x > 0 && cleared[i - 1] || x < width - 1 && cleared[i + 1] || y > 0 && cleared[i - width] || y < height - 1 && cleared[i + width]) rim.push(i);
  }
  rim.forEach(unmix);
  for (let n = 0; n < tail; n++) unmix(queue[n]);
  const pad = Math.round(width * 0.015), x = Math.max(0, left - pad), y = Math.max(0, top - pad);
  return { x, y, width: Math.min(width, right + pad) - x, height: Math.min(height, bottom + pad) - y };
}

/** A shadow lies around a product. Cleared grey with product on all four sides of it is the product. */
function wentInside(cleared: Uint8Array, low: (i: number) => number, width: number, height: number): boolean {
  const first = new Int32Array(width).fill(height), last = new Int32Array(width).fill(-1);
  let solid = 0, grey = 0, inside = 0;
  for (let i = 0; i < cleared.length; i++) if (!cleared[i]) { const x = i % width, y = (i - x) / width; solid++; if (y < first[x]) first[x] = y; last[x] = y; }
  for (let y = 0; y < height; y++) {
    let left = 0, right = width - 1;
    while (left < width && cleared[y * width + left]) left++;
    while (right > left && cleared[y * width + right]) right--;
    for (let x = 0; x < width; x++) {
      const i = y * width + x;
      if (!cleared[i] || low(i) > 244) continue;
      grey++;
      if (x > left && x < right && y > first[x] && y < last[x]) inside++;
    }
  }
  return inside > solid * 0.02 || grey > solid;
}

const ready = new Map<string, Promise<HTMLCanvasElement | null>>();
/** One cleaned copy per address. Null means the photo loads but should be shown as it is; a rejection means it did not load. */
export function cleanPhoto(url: string): Promise<HTMLCanvasElement | null> {
  const known = ready.get(url);
  if (known) return known;
  const work = (async () => {
    const image = new Image();
    image.crossOrigin = 'anonymous'; image.referrerPolicy = 'no-referrer'; image.src = url;
    await image.decode();
    const scale = Math.min(1, 800 / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(image.naturalWidth * scale); canvas.height = Math.round(image.naturalHeight * scale);
    const context = canvas.getContext('2d', { willReadFrequently: true });
    if (!context) return null;
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    try {
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height), box = cutOut(pixels);
      if (!box) return null;
      const result = document.createElement('canvas');
      result.width = box.width; result.height = box.height;
      result.getContext('2d')!.putImageData(pixels, -box.x, -box.y);
      return result;
    } catch { return null; }
  })();
  ready.set(url, work);
  work.catch(() => ready.delete(url));
  return work;
}
