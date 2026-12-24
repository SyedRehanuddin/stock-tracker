/** Takes the white studio background off a product photo, in the browser, and keeps the product's own colours. */
export interface Pixels { data: Uint8ClampedArray; width: number; height: number }
const LIGHT = 248, SHADOW = 120, GREY = 18, SOFT = 6, FAINT = 17;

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
  const outside = tail;
  tail = clearHoles(cleared, low, width, height, queue, tail);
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
  for (let n = 0; n < outside; n++) {
    const at = queue[n] * 4 + 3, x = queue[n] % width;
    unmix(queue[n]);
    // A shadow fades to nothing at its faint end and at the sides of the picture, so it never stops with a hard edge.
    data[at] = Math.max(0, Math.round((data[at] - FAINT) * 255 / (255 - FAINT) * Math.min(1, Math.min(x, width - 1 - x) / (width * 0.07))));
  }
  for (let n = outside; n < tail; n++) data[queue[n] * 4 + 3] = 0;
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

/**
 * Clears white seen through a product, such as the loop of a pair of headphones or the handle of a mug. A label, a page or
 * a screen has something printed on it and stays, and so does a white area that is small or most of the product.
 */
function clearHoles(cleared: Uint8Array, low: (i: number) => number, width: number, height: number, queue: Int32Array, tail: number): number {
  const total = width * height, seen = new Uint8Array(total), white = (i: number) => !cleared[i] && low(i) >= 251;
  for (let start = 0; start < total; start++) {
    if (seen[start] || !white(start)) continue;
    let end = tail, left = width, right = 0, top = height, bottom = 0;
    const add = (i: number) => { if (!seen[i] && white(i)) { seen[i] = 1; queue[end++] = i; } };
    add(start);
    for (let n = tail; n < end; n++) {
      const i = queue[n], x = i % width, y = (i - x) / width;
      left = Math.min(left, x); right = Math.max(right, x); top = Math.min(top, y); bottom = Math.max(bottom, y);
      if (x > 0) add(i - 1);
      if (x < width - 1) add(i + 1);
      if (y > 0) add(i - width);
      if (y < height - 1) add(i + width);
    }
    const size = end - tail;
    const small = size < total * 0.015;
    if (size < total * 0.002 || size > total * 0.22 || printed(new Set(queue.subarray(tail, end)), left, right, top, bottom, width) > size * (small ? 0.03 : 0.004)) continue;
    if (small && !thin(cleared, queue.subarray(tail, end), Math.round((left + right) / 2), Math.round((top + bottom) / 2), width, height)) continue;
    for (let n = tail; n < end; n++) cleared[queue[n]] = 1;
    tail = end;
  }
  return tail;
}
/** A small white area is only a hole when the product around it is thin on most sides, like the strap of a speaker. A white button is not. */
function thin(cleared: Uint8Array, area: Int32Array, x0: number, y0: number, width: number, height: number): boolean {
  const own = new Set(area), most = width * 0.09;
  let open = 0;
  for (const [dx, dy] of [[1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1], [1, -1]]) {
    let between = 0;
    for (let x = x0, y = y0; x >= 0 && y >= 0 && x < width && y < height && between <= most; x += dx, y += dy) {
      const i = y * width + x;
      if (cleared[i]) { open++; break; }
      if (!own.has(i)) between++;
    }
  }
  return open >= 5;
}
/** How many pixels lie inside a white area without belonging to it. */
function printed(area: Set<number>, left: number, right: number, top: number, bottom: number, width: number): number {
  const around = new Set<number>(), next: number[] = [];
  const visit = (x: number, y: number) => { const i = y * width + x; if (x >= left && x <= right && y >= top && y <= bottom && !area.has(i) && !around.has(i)) { around.add(i); next.push(i); } };
  for (let x = left; x <= right; x++) { visit(x, top); visit(x, bottom); }
  for (let y = top; y <= bottom; y++) { visit(left, y); visit(right, y); }
  for (let i = next.pop(); i !== undefined; i = next.pop()) { const x = i % width, y = (i - x) / width; visit(x - 1, y); visit(x + 1, y); visit(x, y - 1); visit(x, y + 1); }
  return (right - left + 1) * (bottom - top + 1) - area.size - around.size;
}

/** The box around everything that is not the white margin, or null when the photo has no white margin. */
export function trimBox({ data, width, height }: Pixels): { x: number; y: number; width: number; height: number } | null {
  let left = width, right = -1, top = height, bottom = -1;
  for (let i = 0; i < width * height; i++) {
    const at = i * 4;
    if (data[at + 3] < 10 || Math.min(data[at], data[at + 1], data[at + 2]) >= 247) continue;
    const x = i % width, y = (i - x) / width;
    left = Math.min(left, x); right = Math.max(right, x); top = Math.min(top, y); bottom = Math.max(bottom, y);
  }
  if (right < left || right - left + 1 > width * 0.985 && bottom - top + 1 > height * 0.985) return null;
  return { x: left, y: top, width: right - left + 1, height: bottom - top + 1 };
}

/** clean: the product alone. Otherwise the photo on white, with its empty margin cut down to an even border. */
export interface Cleaned { canvas: HTMLCanvasElement; clean: boolean }
const canvasOf = (width: number, height: number) => { const canvas = document.createElement('canvas'); canvas.width = Math.max(1, Math.round(width)); canvas.height = Math.max(1, Math.round(height)); return canvas; };
function trimmed(image: HTMLImageElement, source: HTMLCanvasElement, found: ReturnType<typeof trimBox>): HTMLCanvasElement {
  const box = found ?? { x: 0, y: 0, width: source.width, height: source.height };
  const back = image.naturalWidth / source.width, long = Math.max(box.width, box.height) * back, scale = Math.min(3, 800 / long);
  const width = box.width * back * scale, height = box.height * back * scale, border = found ? Math.round(Math.max(width, height) * 0.045) : 0;
  const canvas = canvasOf(width + border * 2, height + border * 2), context = canvas.getContext('2d')!;
  context.fillStyle = '#fff'; context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(image, box.x * back, box.y * back, box.width * back, box.height * back, border, border, width, height);
  return canvas;
}

const ready = new Map<string, Promise<Cleaned | null>>();
/** One prepared copy per address. Null means the photo loads but cannot be read here, so it is shown as it is; a rejection means it did not load. */
export function cleanPhoto(url: string): Promise<Cleaned | null> {
  const known = ready.get(url);
  if (known) return known;
  const work = (async () => {
    const image = new Image();
    image.crossOrigin = 'anonymous'; image.referrerPolicy = 'no-referrer'; image.src = url;
    await image.decode();
    const scale = Math.min(1, 800 / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = canvasOf(image.naturalWidth * scale, image.naturalHeight * scale);
    const context = canvas.getContext('2d', { willReadFrequently: true });
    if (!context) return null;
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    try {
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height), box = cutOut(pixels);
      if (!box) return { canvas: trimmed(image, canvas, trimBox(context.getImageData(0, 0, canvas.width, canvas.height))), clean: false };
      const result = canvasOf(box.width, box.height);
      result.getContext('2d')!.putImageData(pixels, -box.x, -box.y);
      return { canvas: result, clean: true };
    } catch { return null; }
  })();
  ready.set(url, work);
  work.catch(() => ready.delete(url));
  return work;
}
