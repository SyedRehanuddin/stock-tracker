import { cut, type Pixels } from './cutout';

/** Cuts products out of their photos beside the page. */
self.onmessage = ({ data: { id, ...pixels } }: MessageEvent<Pixels & { id: number }>) => {
  try { const found = cut(pixels); self.postMessage({ id, ...found }, { transfer: found.data ? [found.data.buffer as ArrayBuffer] : [] }); } catch { self.postMessage({ id, failed: true }); }
};
