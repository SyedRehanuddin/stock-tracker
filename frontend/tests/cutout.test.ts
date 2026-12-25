import { expect, it } from 'vitest';
import { cutOut, cutPale, trimBox } from '../src/site/cutout';

/** A white picture with a coloured square, and white kept inside the square. */
function picture(background: number, inside: [number, number, number]) {
  const width = 40, height = 40, data = new Uint8ClampedArray(width * height * 4).fill(255);
  for (let i = 0; i < width * height; i++) {
    const x = i % width, y = Math.floor(i / width), square = x >= 10 && x < 30 && y >= 10 && y < 30, label = x >= 18 && x < 22 && y >= 18 && y < 22;
    const colour = label ? [255, 255, 255] : square ? inside : [background, background, background];
    colour.forEach((value, c) => { data[i * 4 + c] = value; });
  }
  return { data, width, height, at: (x: number, y: number) => [...data.slice((y * width + x) * 4, (y * width + x) * 4 + 4)] };
}
it('clears the white around a product and keeps its colours and white labels', () => {
  const photo = picture(255, [30, 60, 160]), box = cutOut(photo);
  expect(photo.at(2, 2)[3]).toBe(0);
  expect(photo.at(14, 14)).toEqual([30, 60, 160, 255]);
  expect(photo.at(20, 20)).toEqual([255, 255, 255, 255]);
  expect(box).toEqual({ x: 9, y: 9, width: 21, height: 21 });
});
it('leaves a photo with a coloured or dark background alone', () => {
  const photo = picture(90, [30, 60, 160]);
  expect(cutOut(photo)).toBeNull();
  expect(photo.at(2, 2)).toEqual([90, 90, 90, 255]);
});
it('leaves a picture alone when nothing but white would remain', () => { expect(cutOut(picture(255, [255, 255, 255]))).toBeNull(); });
it('keeps a silver part that touches the background', () => {
  const photo = picture(255, [232, 232, 234]);
  cutOut(photo);
  expect(photo.at(2, 2)[3]).toBe(0);
  expect(photo.at(14, 14)).toEqual([232, 232, 234, 255]);
});
/** A dark ring on white, such as the loop of a pair of headphones. `printed` puts a mark in the middle of it. */
function ring(printed: boolean) {
  const width = 60, data = new Uint8ClampedArray(width * width * 4).fill(255);
  for (let i = 0; i < width * width; i++) {
    const x = i % width, y = Math.floor(i / width), outer = x >= 10 && x < 50 && y >= 10 && y < 50, inner = x >= 20 && x < 40 && y >= 20 && y < 40;
    if (outer && !inner || printed && x >= 28 && x < 32 && y >= 28 && y < 32) for (let c = 0; c < 3; c++) data[i * 4 + c] = 20;
  }
  return { data, width, height: width, clear: (x: number, y: number) => data[(y * width + x) * 4 + 3] === 0 };
}
it('clears white seen through a product, but not a page or a label with something on it', () => {
  const loop = ring(false), label = ring(true);
  cutOut(loop); cutOut(label);
  expect([loop.clear(23, 23), label.clear(23, 23)]).toEqual([true, false]);
});
it('finds the product inside an empty white margin', () => {
  expect(trimBox(picture(255, [30, 60, 160]))).toEqual({ x: 10, y: 10, width: 20, height: 20 });
  expect(trimBox(picture(90, [30, 60, 160]))).toBeNull();
});
it('clears a small loop at the edge of a product, but keeps a small white button on it', () => {
  const width = 200, data = new Uint8ClampedArray(width * width * 4).fill(255);
  for (let i = 0; i < width * width; i++) {
    const x = i % width, y = Math.floor(i / width), body = x >= 40 && x < 160 && y >= 60 && y < 180, button = x >= 90 && x < 110 && y >= 110 && y < 130;
    const strap = x >= 120 && x < 152 && y >= 28 && y < 60, hole = x >= 126 && x < 146 && y >= 34 && y < 60;
    if (body && !button || strap && !hole) for (let c = 0; c < 3; c++) data[i * 4 + c] = 30;
  }
  cutOut({ data, width, height: width });
  expect([data[(45 * width + 136) * 4 + 3], data[(120 * width + 100) * 4 + 3]]).toEqual([0, 255]);
});
/** A white picture painted by a function that gives a grey for each place, or null for white. */
function painted(width: number, paint: (x: number, y: number) => number | null) {
  const data = new Uint8ClampedArray(width * width * 4).fill(255);
  for (let i = 0; i < width * width; i++) { const grey = paint(i % width, Math.floor(i / width)); if (grey !== null) for (let c = 0; c < 3; c++) data[i * 4 + c] = grey; }
  return { data, width, height: width, alpha: (x: number, y: number) => data[(y * width + x) * 4 + 3] };
}
it('cuts out a white product and keeps its white parts, also behind a small gap in the outline', () => {
  const outline = (x: number, y: number) => x >= 60 && x < 240 && y >= 60 && y < 240 && !(x >= 66 && x < 234 && y >= 66 && y < 234) && !(y < 66 && x >= 150 && x < 153);
  const photo = painted(300, (x, y) => outline(x, y) || x >= 110 && x < 190 && y >= 180 && y < 196 ? 215 : null);
  expect(cutPale(photo)).not.toBeNull();
  expect([photo.alpha(10, 10), photo.alpha(150, 150), photo.alpha(63, 150)]).toEqual([0, 255, 255]);
});
it('opens the handle of a pale mug', () => {
  const photo = painted(300, (x, y) => x >= 60 && x < 180 && y >= 60 && y < 240 || x >= 180 && x < 240 && y >= 100 && y < 200 && !(x < 226 && y >= 114 && y < 186) ? 205 : null);
  cutPale(photo);
  expect([photo.alpha(202, 150), photo.alpha(120, 150), photo.alpha(232, 150)]).toEqual([0, 255, 255]);
});
it('keeps a pale part with a clear edge, but fades a shadow', () => {
  const photo = painted(300, (x, y) => x >= 100 && x < 200 && y >= 100 && y < 200 ? 30 : x >= 110 && x < 190 && y >= 30 && y < 100 ? y < 96 ? 222 : 225 : x >= 60 && x < 240 && y >= 200 && y < 240 ? 214 + (y - 200) : null);
  cutOut(photo);
  expect([photo.alpha(150, 60), photo.alpha(150, 150)]).toEqual([255, 255]);
  expect(photo.alpha(150, 225)).toBeLessThan(40);
});
it('leaves a page with a headline whole', () => {
  const page = painted(400, (x, y) => x >= 100 && x < 300 && y >= 150 && y < 350 || y >= 40 && y < 60 && x >= 40 && x < 360 && x % 16 < 8 ? 20 : null);
  expect(cutOut(page)).toBeNull();
  const small = painted(400, (x, y) => x >= 100 && x < 300 && y >= 100 && y < 300 || y >= 380 && y < 384 && x >= 40 && x < 360 && x % 6 < 2 ? 20 : null);
  expect(cutOut(small)).not.toBeNull();
  expect([small.alpha(200, 200), small.alpha(42, 382)]).toEqual([255, 0]);
});
it('keeps the brightest part of a pale product, where it is almost as white as the page', () => {
  const photo = painted(300, (x, y) => x >= 40 && x < 260 && y >= 40 && y < 260 ? Math.round(250 - Math.abs(x - 150) / 4) : null);
  expect(cutPale(photo)).not.toBeNull();
  expect([photo.alpha(150, 46), photo.alpha(150, 150), photo.alpha(150, 254), photo.alpha(20, 20)]).toEqual([255, 255, 255, 0]);
});
