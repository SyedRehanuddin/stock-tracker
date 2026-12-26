"""Where the product is in a photo, by one of two free models:  python shapes.py <model file> <photos> <shapes>

Each model runs in a program of its own, so that its memory is free again before the other one starts.
"""
import os
from pathlib import Path
import sys

import numpy as np
import onnxruntime as ort
from PIL import Image

SIDE = 1024  # What both models were trained on


def shape(session, photo):
    x = np.asarray(photo.resize((SIDE, SIDE), Image.BILINEAR), np.float32) / 255
    x = ((x - [.485, .456, .406]) / [.229, .224, .225]).transpose(2, 0, 1)[None].astype(np.float32)
    y = np.squeeze(session.run(None, {session.get_inputs()[0].name: x})[-1]).astype(np.float32)
    if y.min() < -.01 or y.max() > 1.01:  # One model answers with raw scores.
        y = 1 / (1 + np.exp(-y))
    else:
        y = (y - y.min()) / (y.max() - y.min() + 1e-6)
    return Image.fromarray((y * 255).round().clip(0, 255).astype(np.uint8)).resize(photo.size, Image.BICUBIC)


def main(model, photos, shapes):
    options = ort.SessionOptions()
    options.enable_cpu_mem_arena = options.enable_mem_pattern = False  # Slower, but the large one only fits like this.
    options.intra_op_num_threads = os.cpu_count() or 1  # By itself it uses only half of GitHub's two.
    session = ort.InferenceSession(model, options, providers=['CPUExecutionProvider'])
    Path(shapes).mkdir(parents=True, exist_ok=True)
    for path in sorted(Path(photos).glob('*.png')):
        shape(session, Image.open(path).convert('RGB')).save(Path(shapes) / path.name)


if __name__ == '__main__':
    main(*sys.argv[1:])
