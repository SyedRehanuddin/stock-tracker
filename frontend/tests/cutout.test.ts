import { expect, it } from 'vitest';
import { cutOut } from '../src/site/cutout';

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
