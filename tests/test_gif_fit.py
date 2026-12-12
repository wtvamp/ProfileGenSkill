"""fit_gif keeps persona GIFs under viewers' size limits (Orbweaver refuses GIFs over 16 MB)."""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

Image = pytest.importorskip("PIL.Image")

from profilegen import gif  # noqa: E402


def _noisy_gif(side=256, frames=12, duration=100) -> bytes:
    """Random noise compresses terribly, so a small GIF is still 'too big' for a tiny cap."""
    imgs = [Image.frombytes("RGB", (side, side), os.urandom(side * side * 3)) for _ in range(frames)]
    pal = [im.convert("P", palette=Image.ADAPTIVE) for im in imgs]
    buf = io.BytesIO()
    pal[0].save(buf, format="GIF", save_all=True, append_images=pal[1:], duration=duration, loop=0)
    return buf.getvalue()


def test_the_default_cap_is_under_16_mb_however_a_viewer_counts():
    assert gif.MAX_GIF_BYTES < 16_000_000 < 16 * 1024 * 1024


def test_a_gif_within_the_cap_is_returned_untouched():
    data = _noisy_gif(side=64, frames=3)
    out, info = gif.fit_gif(data, len(data))
    assert out is data and info == {"bytes": len(data), "shrunk": False}


def test_resolution_is_reduced_before_any_frame_is_dropped():
    data = _noisy_gif(side=512, frames=6)
    out, info = gif.fit_gif(data, int(len(data) * 0.7))
    im = Image.open(io.BytesIO(out))
    assert info["shrunk"] and len(out) <= int(len(data) * 0.7)
    assert im.n_frames == 6 and im.size[0] < 512 and im.size[0] >= 256
    assert im.info.get("loop") == 0


def test_frames_are_dropped_only_when_the_smallest_size_is_still_too_big():
    data = _noisy_gif(side=256, frames=12, duration=100)
    out, info = gif.fit_gif(data, int(len(data) * 0.6))
    im = Image.open(io.BytesIO(out))
    assert info["frames"] == 6 and im.n_frames == 6 and len(out) <= int(len(data) * 0.6)
    total = 0
    for i in range(im.n_frames):
        im.seek(i)
        total += im.info["duration"]
    assert total == 1200  # playback speed unchanged: survivors take the dropped frames' time


def test_an_impossible_cap_is_an_error_not_a_silent_oversize():
    with pytest.raises(RuntimeError, match="cannot be shrunk"):
        gif.fit_gif(_noisy_gif(side=256, frames=8), 1000)
