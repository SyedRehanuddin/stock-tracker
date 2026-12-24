import { expect, it } from 'vitest';
import { cutOut, trimBox } from '../src/site/cutout';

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
