"""GIF assembly and normalization. Pure image processing, no network calls. Requires Pillow.
Dispatch between the synthetic path (below) and a backend's native animation workflow (ComfyUI/
grok-cli) happens in scripts/make_gif.py, not here.

Also owns ``square_crop_gif`` -- native (generative) GIF backends commonly return whatever
aspect ratio the underlying video model defaults to, not the square shape a profile picture
needs. Observed in practice: a Wan2.2 image-to-video ComfyUI workflow returned a 448x640
(portrait) GIF from a 1024x1024 square source PNG, which then looked stretched wherever it was
displayed as a circular/square avatar. ``scripts/make_gif.py`` runs every native-mode result
through this before writing it, mirroring what ``scripts/generate_image.py`` already does for
still images.
"""
from __future__ import annotations

import io
import math

try:
    from PIL import Image

    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False


def synthesize_gif(png_bytes: bytes, frames: int = 24, duration_ms: int = 80) -> bytes:
    """Produce a looping GIF: a slow zoom (1.00 -> 1.06 -> 1.00) plus a slight horizontal
    drift, from a single source image. Deterministic and free of any generation cost.
    """
    if not _HAS_PIL:
        raise RuntimeError("Pillow is required for GIF synthesis: pip install Pillow")

    base = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    width, height = base.size
    max_zoom = 0.06
    max_drift = max(2, width // 200)

    gif_frames = []
    for i in range(frames):
        # Ping-pong 0 -> 1 -> 0 across the sequence via a sine wave.
        phase = math.sin(math.pi * i / max(1, frames - 1))
        zoom = 1.0 + max_zoom * phase
        drift = int(max_drift * phase)

        scaled_w = max(1, round(width * zoom))
        scaled_h = max(1, round(height * zoom))
        scaled = base.resize((scaled_w, scaled_h), Image.LANCZOS)

        left = (scaled_w - width) // 2 + drift
        top = (scaled_h - height) // 2
        left = max(0, min(left, scaled_w - width))
        top = max(0, min(top, scaled_h - height))

        cropped = scaled.crop((left, top, left + width, top + height))
        gif_frames.append(cropped.convert("P", palette=Image.ADAPTIVE))

    buf = io.BytesIO()
    gif_frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=gif_frames[1:],
        duration=duration_ms,
        loop=0,
        optimize=False,
    )
    return buf.getvalue()


def square_crop_gif(data: bytes) -> tuple[bytes, int, int]:
    """Center-crop every frame of an animated GIF to square, preserving per-frame duration and
    loop count. Returns (cropped_gif_bytes, frame_count, side_length).

    Use this on any native (generative) GIF/video-backend result before writing it -- a video
    model choosing its own default resolution independent of the source still image's aspect
    ratio is a normal, observed occurrence, not an edge case.
    """
    if not _HAS_PIL:
        raise RuntimeError("Pillow is required for GIF square-cropping: pip install Pillow")

    src = Image.open(io.BytesIO(data))
    n_frames = getattr(src, "n_frames", 1)
    loop = src.info.get("loop", 0)

    cropped_frames = []
    durations = []
    for i in range(n_frames):
        src.seek(i)
        frame = src.convert("RGB")
        w, h = frame.size
        if w != h:
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            frame = frame.crop((left, top, left + side, top + side))
        cropped_frames.append(frame.convert("P", palette=Image.ADAPTIVE))
        durations.append(src.info.get("duration", 80))

    buf = io.BytesIO()
    cropped_frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=cropped_frames[1:],
        duration=durations,
        loop=loop,
        optimize=False,
    )
    return buf.getvalue(), n_frames, cropped_frames[0].size[0]


# Persona GIFs are shown by viewers with hard size limits (Orbweaver refuses GIFs over 16 MB).
# 15,000,000 bytes stays under 16 MB whether the viewer counts decimal or binary megabytes.
MAX_GIF_BYTES = 15_000_000
_MIN_SIDE = 256


def _encode(frames: list, durations: list[int], loop: int) -> bytes:
    buf = io.BytesIO()
    pal = [f.convert("P", palette=Image.ADAPTIVE) for f in frames]
    pal[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=pal[1:],
        duration=durations,
        loop=loop,
        optimize=True,
    )
    return buf.getvalue()


def fit_gif(data: bytes, max_bytes: int = MAX_GIF_BYTES) -> tuple[bytes, dict]:
    """Shrink an animated GIF until it is at most ``max_bytes``; a GIF already small enough is
    returned untouched. Returns (gif_bytes, info) where info reports what changed: ``bytes``,
    ``side``, ``frames`` and ``shrunk``.

    Resolution goes first, in steps of 1/8 down to 256 px, keeping every frame so the motion
    stays smooth. Only if that is not enough are alternate frames dropped, each survivor taking
    the dropped frame's time so playback speed is unchanged, and the resolution ladder repeats.
    Raises RuntimeError if even 256 px at a handful of frames does not fit.
    """
    if len(data) <= max_bytes:
        return data, {"bytes": len(data), "shrunk": False}
    if not _HAS_PIL:
        raise RuntimeError("Pillow is required to shrink a GIF: pip install Pillow")

    src = Image.open(io.BytesIO(data))
    loop = src.info.get("loop", 0)
    frames, durations = [], []
    for i in range(getattr(src, "n_frames", 1)):
        src.seek(i)
        frames.append(src.convert("RGB"))
        durations.append(src.info.get("duration", 80))
    full_side = frames[0].size[0]

    while True:
        side = full_side
        while side >= _MIN_SIDE:
            size = (side, round(side * frames[0].size[1] / frames[0].size[0]))
            scaled = frames if side == full_side else [f.resize(size, Image.LANCZOS) for f in frames]
            out = _encode(scaled, durations, loop)
            if len(out) <= max_bytes:
                return out, {"bytes": len(out), "side": side, "frames": len(frames), "shrunk": True}
            side = side - full_side // 8
        if len(frames) <= 4:
            raise RuntimeError(f"GIF cannot be shrunk under {max_bytes} bytes")
        frames = frames[::2]
        durations = [sum(durations[i : i + 2]) for i in range(0, len(durations), 2)][: len(frames)]
