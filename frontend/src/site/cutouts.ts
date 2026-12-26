import headphones from './cut/headphones.webp';
import keyboard from './cut/keyboard.webp';
import lego from './cut/lego.webp';
import speaker from './cut/speaker.webp';
import watch from './cut/watch.webp';

/** The photos of the demo products without their white background, made and checked by hand. Every other photo is shown as the shop sends it. */
const cutouts: Record<string, string> = { '61O3iMlnJIL': headphones, '61wdrz1rzKL': keyboard, '81ajv5zIjfL': lego, '711IzMtlmkL': speaker, '61ybeKQto8L': watch };
/** Found by the code of the photo, so a new photo from the shop is never mixed up with an old one. */
export const cutout = (url: string | null) => cutouts[/^https:\/\/m\.media-amazon\.com\/images\/I\/([^./]+)\./.exec(url ?? '')?.[1] ?? ''] ?? null;

/** The same as the filter in index.html, so the place around a photo has exactly its colour. */
const WARM = [.984, .965, .918];
/** The colour along the edge of a photo as it is shown, or null when the photo is see-through there. */
export function edgeColour(data: ArrayLike<number>, width: number, height: number): string | null {
  const edge: number[] = [];
  for (let i = 0; i < width * height; i++) { const x = i % width, y = Math.floor(i / width); if (!x || !y || x === width - 1 || y === height - 1) edge.push(i * 4); }
  if (edge.filter(at => data[at + 3] < 250).length > edge.length * .2) return null;
  const middle = (part: number) => edge.map(at => data[at + part]).sort((a, b) => a - b)[edge.length >> 1];
  return `rgb(${Math.round(middle(0) * WARM[0])}, ${Math.round(middle(1) * WARM[1])}, ${Math.round(middle(2) * WARM[2])})`;
}
/** Read from a small copy, so it costs nothing. White when the photo may not be read, as nearly every shop photo is. */
export function paperOf(image: HTMLImageElement): string | null {
  const side = 48, canvas = document.createElement('canvas');
  canvas.width = canvas.height = side;
  try {
    const context = canvas.getContext('2d', { willReadFrequently: true })!;
    context.drawImage(image, 0, 0, side, side);
    return edgeColour(context.getImageData(0, 0, side, side).data, side, side);
  } catch { return /\.(png|webp)$/i.test(image.src) ? null : 'rgb(251, 246, 234)'; }
}
