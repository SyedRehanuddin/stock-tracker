/** Takes the white studio background off a product photo, in the browser, and keeps the product's own colours. */
export interface Pixels { data: Uint8ClampedArray; width: number; height: number }
const LIGHT = 248, SHADOW = 120, GREY = 18, SOFT = 6, FAINT = 17, PURE = 247, FAINTEST = 251, PIECE = 0.0112;

interface Box { x: number; y: number; width: number; height: number }
const lowest = (data: Uint8ClampedArray) => { const low = new Uint8Array(data.length / 4); for (let i = 0, at = 0; i < low.length; i++, at += 4) low[i] = Math.min(data[at], data[at + 1], data[at + 2]); return low; };

/** Distance of every pixel to the nearest marked one, up to a small error. */
function distance(marked: (i: number) => boolean, width: number, height: number): Float32Array {
  const far = new Float32Array(width * height), side = Math.SQRT2;
  for (let i = 0; i < far.length; i++) far[i] = marked(i) ? 0 : 1e6;
  for (let i = 0, y = 0; y < height; y++) for (let x = 0; x < width; x++, i++) {
    let best = far[i];
    if (!best) continue;
    if (x > 0) best = Math.min(best, far[i - 1] + 1);
    if (y > 0) { best = Math.min(best, far[i - width] + 1); if (x > 0) best = Math.min(best, far[i - width - 1] + side); if (x < width - 1) best = Math.min(best, far[i - width + 1] + side); }
    far[i] = best;
  }
  for (let i = far.length - 1, y = height - 1; y >= 0; y--) for (let x = width - 1; x >= 0; x--, i--) {
    let best = far[i];
    if (!best) continue;
    if (x < width - 1) best = Math.min(best, far[i + 1] + 1);
    if (y < height - 1) { best = Math.min(best, far[i + width] + 1); if (x > 0) best = Math.min(best, far[i + width - 1] + side); if (x < width - 1) best = Math.min(best, far[i + width + 1] + side); }
    far[i] = best;
  }
  return far;
}

/**
 * The white around a product, found with a ball that rolls in from the edge of the picture. It does not fit through a small gap
 * in an outline, so white parts of the product are not reached. Marked with 1. Null when the edge of the picture is not white.
 */
function around(low: Uint8Array, width: number, height: number, pale: boolean): Uint8Array | null {
  const total = width * height, ball = Math.max(3, Math.round(Math.max(width, height) * 0.008));
  let edge = 0, white = 0;
  const border = (i: number) => { edge++; if (low[i] >= 245) white++; };
  for (let x = 0; x < width; x++) { border(x); border(total - 1 - x); }
  for (let y = 0; y < height; y++) { border(y * width); border(y * width + width - 1); }
  if (white < edge * 0.6) return null;
  // A saved photo is noisy next to an outline, so white is judged on the average of a pixel and the eight around it.
  const mean = new Uint16Array(total);
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    const i = y * width + x, a = x > 0 ? 1 : 0, b = x < width - 1 ? 1 : 0;
    mean[i] = low[i - a] + low[i] + low[i + b] + (y > 0 ? low[i - width - a] + low[i - width] + low[i - width + b] : 765) + (y < height - 1 ? low[i + width - a] + low[i + width] + low[i + width + b] : 765);
  }
  const queue = new Int32Array(total);
  const reached = (dark: (i: number) => boolean) => {
    const room = distance(dark, width, height), open = new Uint8Array(total);
    let tail = 0;
    const roll = (i: number) => { if (!open[i] && room[i] > ball) { open[i] = 1; queue[tail++] = i; } };
    for (let x = 0; x < width; x++) { roll(x); roll(total - 1 - x); }
    for (let y = 0; y < height; y++) { roll(y * width); roll(y * width + width - 1); }
    for (let head = 0; head < tail; head++) { const i = queue[head], x = i % width; if (x > 0) roll(i - 1); if (x < width - 1) roll(i + 1); if (i >= width) roll(i - width); if (i < total - width) roll(i + width); }
    const reach = distance(i => open[i] === 1, width, height);
    for (let i = 0; i < total; i++) open[i] = reach[i] <= ball + 0.5 ? 1 : 0;
    return open;
  };
  const wide = reached(i => mean[i] < PURE * 9);
  if (!pale) return wide;
  // A very faint outline, such as the top of a white key, only shows when every trace of grey counts. The noise of the photo
  // counts then too, so that is only done when it saves a whole piece of the product.
  const strict = reached(i => low[i] <= FAINTEST), depth = distance(i => !wide[i] || strict[i] === 1, width, height);
  return depth.some(value => value > PIECE * Math.max(width, height)) ? strict : wide;
}

/**
 * Clears white that is connected to the edge of the picture. Grey is followed only while it changes gently, as a
 * shadow does and the edge of a product does not, so a silver part at the edge of a product stays. Grey stays as a soft shadow.
 * Returns the box around what is left, or null when the photo has no plain background to remove, or when the
 * clearing went into the product itself: a pale product on white cannot be told apart from its background safely.
 */
export function cutOut({ data, width, height }: Pixels): Box | null {
  const total = width * height, light = lowest(data), white = around(light, width, height, false);
  if (!white) return null;
  const cleared = new Uint8Array(total), queue = new Int32Array(total);
  let head = 0, tail = 0;
  const low = (i: number) => light[i], high = (i: number) => Math.max(data[i * 4], data[i * 4 + 1], data[i * 4 + 2]);
  const visit = (i: number, from = 255) => {
    if (cleared[i]) return;
    const min = light[i];
    if (high(i) - min > GREY || min < SHADOW || min < LIGHT && Math.abs(from - min) > SOFT) return;
    cleared[i] = 1; queue[tail++] = i;
  };
  for (let x = 0; x < width; x++) { visit(x); visit(total - 1 - x); }
  for (let y = 0; y < height; y++) { visit(y * width); visit(y * width + width - 1); }
  while (head < tail) {
    const i = queue[head++], x = i % width, from = light[i];
    if (x > 0) visit(i - 1, from);
    if (x < width - 1) visit(i + 1, from);
    if (i >= width) visit(i - width, from);
    if (i < total - width) visit(i + width, from);
  }
  if (tail > total * 0.97 || wentInside(cleared, low, width, height)) return null;
  tail = giveBack(cleared, white, light, width, height, queue, tail, false);
  if (written(cleared, light, width, height)) return null;
  tail = dropSpecks(cleared, width, height, queue, tail, i => { data.fill(255, i * 4, i * 4 + 4); light[i] = 255; white[i] = 1; });
  tail = giveBack(cleared, white, light, width, height, queue, tail, true);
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

/**
 * Pale parts of the product that were cleared through a gap in its outline, such as the side of a white box or the frame of a
 * printed photo, come back. A shadow fades into the white around it. A part of the product ends within a few pixels.
 */
function giveBack(cleared: Uint8Array, white: Uint8Array, low: Uint8Array, width: number, height: number, queue: Int32Array, tail: number, bright: boolean): number {
  const total = width * height, seen = new Uint8Array(total), back = new Uint8Array(total), area = new Int32Array(total);
  let any = false;
  const steps = [-1, 1, -width, width];
  for (let start = 0; start < total; start++) {
    const part = (i: number) => !seen[i] && cleared[i] === 1 && !white[i] && low[i] >= LIGHT === bright;
    if (!part(start)) continue;
    let end = 0, ends = 0, sharp = 0;
    const add = (i: number, step: number) => {
      if (part(i)) { seen[i] = 1; area[end++] = i; return; }
      if (bright || !white[i]) return;
      ends++;
      const deep = i - step * 5;
      if (deep >= 0 && deep < total && low[deep] < 240) sharp++;
    };
    seen[start] = 1; area[end++] = start;
    for (let n = 0; n < end; n++) {
      const i = area[n], x = i % width;
      if (x > 0) add(i - 1, steps[0]);
      if (x < width - 1) add(i + 1, steps[1]);
      if (i >= width) add(i - width, steps[2]);
      if (i < total - width) add(i + width, steps[3]);
    }
    if (end < total * 0.0015 || !bright && (ends < Math.sqrt(end) || sharp < ends * 0.6)) continue;
    any = true;
    for (let n = 0; n < end; n++) back[area[n]] = 1;
  }
  if (!any) return tail;
  const near = distance(i => back[i] === 1, width, height);
  let kept = 0;
  for (let n = 0; n < tail; n++) { const i = queue[n]; if (near[i] <= 3 && !white[i]) cleared[i] = 0; else queue[kept++] = i; }
  return kept;
}
/** The parts of a picture that hang together, largest first. */
function pieces(part: (i: number) => boolean, width: number, height: number): Int32Array[] {
  const total = width * height, seen = new Uint8Array(total), area = new Int32Array(total), all: Int32Array[] = [];
  let end = 0;
  const add = (i: number) => { if (!seen[i] && part(i)) { seen[i] = 1; area[end++] = i; } };
  for (let start = 0; start < total; start++) {
    if (seen[start] || !part(start)) continue;
    const from = end;
    add(start);
    for (let n = from; n < end; n++) { const i = area[n], x = i % width; if (x > 0) add(i - 1); if (x < width - 1) add(i + 1); if (i >= width) add(i - width); if (i < total - width) add(i + width); }
    all.push(area.subarray(from, end));
  }
  return all.sort((a, b) => b.length - a.length);
}
/** How high a piece is. */
function spread(piece: Int32Array, width: number): number { let top = Infinity, bottom = 0; for (const i of piece) { const y = Math.floor(i / width); top = Math.min(top, y); bottom = Math.max(bottom, y); } return bottom - top; }
/** Whether there is a headline or a paragraph beside the product. Such a picture is a page of its own and stays whole. */
function written(cleared: Uint8Array, low: Uint8Array, width: number, height: number): boolean {
  const total = width * height, main = new Uint8Array(total), [largest] = pieces(i => !cleared[i], width, height);
  largest?.forEach(i => { main[i] = 1; });
  return pieces(i => !cleared[i] && !main[i] && low[i] < 170, width, height).filter(piece => piece.length > total * 0.00009 && piece.length < total * 0.004).length > 14;
}
/** Small print beside a product, such as a copyright line, is not the product. */
function dropSpecks(cleared: Uint8Array, width: number, height: number, queue: Int32Array, tail: number, wipe?: (i: number) => void): number {
  const total = width * height, all = pieces(i => !cleared[i], width, height), largest = all[0]?.length ?? 0;
  // One letter, or without the white around it taken away yet, one line.
  const small = all.slice(1).filter(piece => piece.length < total * 0.0006 || !wipe && spread(piece, width) < height * 0.07);
  const dropped = small.reduce((sum, piece) => sum + piece.length, 0);
  if (dropped > largest * 0.05) return tail;
  for (const piece of small) for (const i of piece) { cleared[i] = 1; queue[tail++] = i; }
  // The soft edge of a letter and the white between two letters go with it.
  if (wipe) for (const piece of small) for (const i of piece) for (let y = -4; y <= 4; y++) for (let x = -4; x <= 4; x++) { const at = i + y * width + x; if (at >= 0 && at < total && cleared[at]) wipe(at); }
  return tail;
}
/** A shadow lies around a product. Cleared grey with product on all four sides of it is the product. */
function wentInside(cleared: Uint8Array, low: (i: number) => number, width: number, height: number): boolean {
  const first = new Int32Array(width).fill(height), last = new Int32Array(width).fill(-1);
  let solid = 0, grey = 0, inside = 0, pale = 0;
  for (let i = 0; i < cleared.length; i++) if (!cleared[i]) { const x = i % width, y = (i - x) / width; solid++; if (low(i) > SHADOW) pale++; if (y < first[x]) first[x] = y; last[x] = y; }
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
  // Grey between the parts of a dark or strongly coloured product is its shadow. In a pale product it can be the product.
  return inside > solid * (pale < solid * 0.25 ? 0.15 : 0.02) || grey > solid;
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
function thin(cleared: Uint8Array, area: Int32Array, x0: number, y0: number, width: number, height: number, sides = 5): boolean {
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
  return open >= sides;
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

/** Background seen through a pale product, like the handle of a white mug. It ends at an outline all around. A bright spot on the product fades out. */
function clearLoops(cleared: Uint8Array, low: Uint8Array, width: number, height: number) {
  const total = width * height, seen = new Uint8Array(total), area = new Int32Array(total);
  for (let start = 0; start < total; start++) {
    if (seen[start] || cleared[start] || low[start] < 247) continue;
    let end = 0, ends = 0, sharp = 0;
    const add = (i: number, step: number, inside: boolean) => {
      if (!inside || seen[i]) return;
      if (!cleared[i] && low[i] >= 247) { seen[i] = 1; area[end++] = i; return; }
      ends++;
      for (let n = 0, at = i; n < 5 && at >= 0 && at < total; n++, at += step) if (low[at] < 232) { sharp++; break; }
    };
    seen[start] = 1; area[end++] = start;
    for (let n = 0; n < end; n++) { const i = area[n], x = i % width; add(i - 1, -1, x > 0); add(i + 1, 1, x < width - 1); add(i - width, -width, i >= width); add(i + width, width, i < total - width); }

    if (end < total * 0.002 || sharp < ends * 0.5) continue;
    let left = width, right = 0, top = height, bottom = 0;
    for (let n = 0; n < end; n++) { const x = area[n] % width, y = (area[n] - x) / width; left = Math.min(left, x); right = Math.max(right, x); top = Math.min(top, y); bottom = Math.max(bottom, y); }
    const own = area.subarray(0, end);
    if (printed(new Set(own), left, right, top, bottom, width) > end * 0.01 || !thin(cleared, own, Math.round((left + right) / 2), Math.round((top + bottom) / 2), width, height, 4)) continue;
    for (let n = 0; n < end; n++) cleared[area[n]] = 1;
  }
}
/** The shadow under a pale product becomes a see-through one. From below it gets darker with every pixel, which a product does not. */
function floorShadow({ data, width, height }: Pixels, low: Uint8Array, cleared: Uint8Array) {
  const neutral = (i: number) => Math.max(data[i * 4], data[i * 4 + 1], data[i * 4 + 2]) - low[i] <= GREY;
  const depth = new Int32Array(width), ends = new Int32Array(width).fill(-1), fadeAt = (x: number) => Math.min(1, Math.min(x, width - 1 - x) / (width * 0.07));
  const seeThrough = (x: number, y: number) => { const at = (y * width + x) * 4; data.fill(0, at, at + 3); data[at + 3] = Math.round((255 - low[y * width + x]) * fadeAt(x)); };
  for (let x = 0; x < width; x++) {
    let bottom = height - 1;
    while (bottom >= 0 && cleared[bottom * width + x]) bottom--;
    if (bottom < 0) continue;
    let top = bottom;
    while (top > 0 && !cleared[(top - 1) * width + x]) top--;
    // Beside the product there is nothing but shadow: darker towards the middle and white at both ends.
    let flat = 0, grey = true, dark = 255;
    for (let y = top; y <= bottom; y++) { const i = y * width + x; grey &&= neutral(i); dark = Math.min(dark, low[i]); if (y > top && Math.abs(low[i] - low[i - width]) < 2) flat++; }
    if (grey && bottom - top < height * 0.05 && dark < 225 && flat <= (bottom - top) * 0.4 && low[top * width + x] > 215 && low[bottom * width + x] > 215) { for (let y = top; y <= bottom; y++) seeThrough(x, y); continue; }
    ends[x] = bottom;
    let last = 256, still = 0;
    for (let y = bottom; y > top; y--) {
      const i = y * width + x, value = low[i];
      if (!neutral(i) || value > last + 3) break;
      still = last - value < 2 ? still + 1 : 0;
      if (still > 1) break;
      last = value; depth[x] = bottom - y + 1;
    }
    if (last > 120 || depth[x] < 4) depth[x] = 0;
  }
  // One noisy column follows the columns around it, and a short stretch is a dark part of the product.
  const middle = (all: Int32Array, x: number, reach = 6) => { const some = [...all.subarray(Math.max(0, x - reach), x + reach + 1)].sort((a, b) => a - b); return some[some.length >> 1]; };
  const usual = depth.map((_, x) => ends[x] < 0 ? 0 : middle(depth, x) || middle(depth, x, Math.round(width * 0.04)));
  // Where the noise of the photo makes the shadow reach a little lower for a few columns, the lower bit would stay as a white crumb.
  const side = Math.round(width * 0.022), over = (all: Int32Array, pick: (...n: number[]) => number) => all.map((_, x) => pick(...all.subarray(Math.max(0, x - side), x + side + 1)));
  const level = over(over(ends, Math.min), Math.max), crumb = (x: number) => { if (ends[x] - level[x] > width * 0.016) return false; for (let y = level[x] + 1; y <= ends[x]; y++) if (low[y * width + x] < 190) return false; return true; };
  for (let from = 0, to; from < width; from = to + 1) {
    for (to = from; to < width && usual[to] > 0; to++);
    if (to - from < width * 0.08) continue;
    for (let x = from; x < to; x++) {
      const floor = crumb(x) ? Math.min(level[x], middle(ends, x)) : middle(ends, x);
      for (let y = Math.max(ends[x], floor); y > floor; y--) data[(y * width + x) * 4 + 3] = 0;
      for (let y = Math.min(ends[x], floor); y > floor - usual[x]; y--) if (neutral(y * width + x)) seeThrough(x, y);
    }
  }
}
/** For a product as pale as its background: only the white around it goes, and everything inside its outline stays as it is. */
export function cutPale({ data, width, height }: Pixels): Box | null {
  const total = width * height, low = lowest(data), cleared = around(low, width, height, true);
  if (!cleared) return null;
  clearLoops(cleared, low, width, height);
  if (written(cleared, low, width, height)) return null;
  dropSpecks(cleared, width, height, new Int32Array(total), 0);
  const share = new Uint8Array(total);
  let left = width, right = -1, top = height, bottom = -1;
  for (let i = 0; i < total; i++) {
    if (cleared[i]) continue;
    const x = i % width, y = (i - x) / width;
    let kept = 0, count = 0;
    for (let b = Math.max(0, y - 1); b <= Math.min(height - 1, y + 1); b++) for (let a = Math.max(0, x - 1); a <= Math.min(width - 1, x + 1); a++) { kept += 1 - cleared[b * width + a]; count++; }
    share[i] = Math.round(Math.max(0, Math.min(1, (kept / count - 0.35) / 0.65)) * 255);
    left = Math.min(left, x); right = Math.max(right, x); top = Math.min(top, y); bottom = Math.max(bottom, y);
  }
  if (right < left) return null;
  for (let i = 0; i < total; i++) data[i * 4 + 3] = share[i];
  floorShadow({ data, width, height }, low, cleared);
  return { x: left, y: top, width: right - left + 1, height: bottom - top + 1 };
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

/** The pixels with the background taken off and the box around the product, or no pixels and the box inside the white margin. */
export interface Cut { data: Uint8ClampedArray | null; box: Box | null }
export function cut(pixels: Pixels): Cut {
  const { width, height } = pixels, copy = () => ({ data: pixels.data.slice(), width, height });
  for (const way of [cutOut, cutPale]) { const tried = copy(), box = way(tried); if (box) return { data: tried.data, box }; }
  return { data: null, box: trimBox(pixels) };
}

type Waiting = { done: (cut: Cut) => void; failed: (error: unknown) => void };
const helpers: { worker: Worker; waiting: Map<number, Waiting> }[] = [];
let asked = 0;
/** The counting takes up to a second for a large photo, so it runs beside the page and the page stays quick to react. Fails where that is not possible. */
function cutAside(pixels: Pixels): Promise<Cut> {
  const id = asked++, place = id % 2;
  if (!helpers[place]) {
    const worker = new Worker(new URL('./cutout.worker.ts', import.meta.url), { type: 'module' }), waiting = new Map<number, Waiting>();
    worker.onmessage = ({ data }: MessageEvent<Cut & { id: number; failed?: boolean }>) => { const one = waiting.get(data.id); waiting.delete(data.id); if (data.failed) one?.failed(new Error('This photo could not be cut out.')); else one?.done(data); };
    worker.onerror = () => { delete helpers[place]; worker.terminate(); waiting.forEach(one => one.failed(new Error('The helper did not start.'))); waiting.clear(); };
    helpers[place] = { worker, waiting };
  }
  const { worker, waiting } = helpers[place];
  return new Promise<Cut>((done, failed) => { waiting.set(id, { done, failed }); worker.postMessage({ id, ...pixels }); });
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
      const { data, width, height } = context.getImageData(0, 0, canvas.width, canvas.height), pixels = { data, width, height }, found = await (async () => cutAside(pixels))().catch(() => cut(pixels));
      if (!found.data || !found.box) return { canvas: trimmed(image, canvas, found.box), clean: false };
      const { box } = found, result = canvasOf(box.width, box.height), alone = new ImageData(width, height);
      alone.data.set(found.data);
      result.getContext('2d')!.putImageData(alone, -box.x, -box.y);
      return { canvas: result, clean: true };
    } catch { return null; }
  })();
  ready.set(url, work);
  work.catch(() => ready.delete(url));
  return work;
}
