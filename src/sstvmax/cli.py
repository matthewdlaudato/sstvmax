"""Command-line tool for testing the SSTV engine with WAV files.

    sstvmax-cli encode photo.jpg out.wav --mode martin1 [--fit letterbox]
    sstvmax-cli decode recording.wav [out.png]     (decodes every image found)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.io import wavfile

from .dsp import MODES, decode, encode
from .imaging import fit_to_frame


def read_wav(path) -> tuple[np.ndarray, int]:
    rate, data = wavfile.read(path)
    if data.ndim > 1:
        data = data[:, 0]                                    # first channel
    if np.issubdtype(data.dtype, np.integer):
        data = data.astype(np.float64) / np.iinfo(data.dtype).max
    return data.astype(np.float64), int(rate)


def cmd_encode(a) -> int:
    mode = MODES[a.mode]
    img = fit_to_frame(Image.open(a.image), mode.width, mode.height, a.fit)
    x = encode(img, mode, a.rate, gain=a.gain)
    wavfile.write(a.out, a.rate, (x * 32767).astype(np.int16))
    print(f"{mode.name}: {len(x) / a.rate:.1f} s -> {a.out}")
    return 0


def cmd_decode(a) -> int:
    x, rate = read_wav(a.wav)
    stem = Path(a.out).with_suffix("") if a.out else Path(a.wav).with_suffix("")
    pos, n = 0, 0
    while True:
        r = decode(x, rate, search_from=pos)
        if r is None:
            break
        n += 1
        out = f"{stem}.png" if n == 1 and a.out else f"{stem}_{n}.png"
        r.image.save(out)
        print(f"{r.mode.name} at {r.start_sample / rate:.1f} s  "
              f"lines {r.lines_received}  synced {r.lines_synced}  "
              f"slant {r.slant_ppm:+.0f} ppm  tuning {r.freq_offset_hz:+.1f} Hz  -> {out}")
        pos = r.end_sample
    if n == 0:
        print("No SSTV image found.")
        return 1
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="sstvmax-cli", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("encode", help="picture -> SSTV WAV")
    e.add_argument("image")
    e.add_argument("out")
    e.add_argument("--mode", default="martin1", choices=sorted(MODES))
    e.add_argument("--fit", default="crop", choices=["crop", "letterbox"])
    e.add_argument("--rate", type=int, default=48000)
    e.add_argument("--gain", type=float, default=0.8)
    e.set_defaults(func=cmd_encode)

    d = sub.add_parser("decode", help="WAV -> picture(s)")
    d.add_argument("wav")
    d.add_argument("out", nargs="?")
    d.set_defaults(func=cmd_decode)

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
