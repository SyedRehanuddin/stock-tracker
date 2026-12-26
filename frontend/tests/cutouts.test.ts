import { describe, expect, it } from 'vitest';
import { demoProducts } from '../src/site/demo-data';
import { cutout, edgeColour } from '../src/site/cutouts';

const picture = (edge: number[], inside: number[], side = 10) => Array.from({ length: side * side }, (_, i) => { const x = i % side, y = Math.floor(i / side); return !x || !y || x === side - 1 || y === side - 1 ? edge : inside; }).flat();
describe('photos', () => {
  it('has a picture without a background for every demo product, and for no other', () => {
    expect(demoProducts.map(product => cutout(product.image_url)).filter(Boolean)).toHaveLength(demoProducts.length);
    for (const other of [null, 'https://m.media-amazon.com/images/I/71abcdefghi._SL800_.jpg', 'https://rukminim2.flixcart.com/61O3iMlnJIL.jpg']) expect(cutout(other)).toBeNull();
  });
  it('reads the colour along the edge, as the warm filter shows it', () => {
    expect(edgeColour(picture([255, 255, 255, 255], [0, 0, 0, 255]), 10, 10)).toBe('rgb(251, 246, 234)');
    expect(edgeColour(picture([100, 100, 100, 255], [255, 255, 255, 255]), 10, 10)).toBe('rgb(98, 97, 92)');
  });
  it('leaves a see-through photo without a colour', () => expect(edgeColour(picture([0, 0, 0, 0], [9, 9, 9, 255]), 10, 10)).toBeNull());
});
