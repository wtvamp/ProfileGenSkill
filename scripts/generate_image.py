#!/usr/bin/env python3
"""CLI: build a PromptSpec from raw prompt-file text and generate an image via the chosen backend.

The subject/style description is read verbatim from --prompt-file, then run through
profilegen.prompt.build() -- which appends the backend-appropriate NSFW clause when --nsfw is
set (a suggestive/artistic clause for hosted backends with a vendor classifier -- chatgpt/grok/
grok-cli -- vs. a direct/explicit clause for comfyui, which has none) and fills in the default
negative prompt. Callers (SKILL.md) should NOT hand-append an NSFW clause themselves -- this is
code-enforced specifically so the right phrasing is used regardless of what gets typed into the
prompt file, per profilegen/prompt.py's module docstring.

This is explicitly a profile-*picture* generator -- the output is meant to work as a circular/
square avatar -- so when Pillow is available the saved image is always center-cropped to
square, regardless of what the backend returned or claimed. This matters because not every
backend actually controls its own output size: Grok's API in particular ignores width/height
entirely and can return any aspect ratio, and a non-square image rendered into a square/circular
avatar frame without preserving aspect ratio is what "stretched profile picture" bugs look like
in practice. `width`/`height` in the printed JSON are always the image's real, final (already
square, when Pillow is available) dimensions -- never a backend's requested-but-unverified size.

**Costumes** (see profilegen/costumes.py): --costume "<outfit>" plus --reference-image <the
persona's base still> makes the same person in a new outfit. A backend that can edit an image
(``supports_edit``) is handed the still with an instruction to change only the clothing
(``prompt.costume_edit_instruction``) -- that is what keeps the face identical. One that can't
(grok-cli, or ComfyUI with no ``comfyui_edit_workflow``) falls back to a fresh generation from the
prompt file plus the outfit at the given --seed, and reports ``face_may_drift: true``. A GIF
reference is reduced to its first frame.

Prints one JSON object to stdout: {"path", "backend", "model", "seed", "width", "height",
"positive_prompt", "negative_prompt", "method"} (``method`` is ``generate``, ``edit`` or ``seed``,
plus ``face_may_drift`` for ``seed``) on success, or {"error": "..."} with a nonzero exit code
on failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from profilegen import config, prompt  # noqa: E402
from profilegen.backends import get_backend  # noqa: E402
from profilegen.backends.base import BackendError, NotSupported, PromptSpec  # noqa: E402
from profilegen.config import ConfigError  # noqa: E402

try:
    from PIL import Image
    import io

    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False


def _read_text(path: str | None) -> str | None:
    if not path:
        return None
    return Path(path).read_text(encoding="utf-8").strip()


def _save_squared(data: bytes, out_path: Path) -> tuple[str, int, int]:
    """Decode ``data``, center-crop to square if it isn't already, and save to ``out_path``
    (as PNG if its suffix says so, else in the decoded image's own format). Returns
    (actual_path, width, height) of what was actually written -- always square.
    """
    img = Image.open(io.BytesIO(data)).convert("RGB")
    w, h = img.size
    if w != h:
        side = min(w, h)
        left = (w - side) // 2
        top = (h - side) // 2
        img = img.crop((left, top, left + side, top + side))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    save_format = "PNG" if out_path.suffix.lower() == ".png" else "JPEG"
    if save_format == "JPEG" and out_path.suffix.lower() not in (".jpg", ".jpeg"):
        out_path = out_path.with_suffix(".jpg")
    img.save(out_path, format=save_format)
    return str(out_path), img.width, img.height


def _save_raw(data: bytes, fmt: str, out_path: Path) -> str:
    """Fallback with no Pillow available: write the backend's bytes as-is (no cropping/
    conversion possible), at the correct extension for its actual format.
    """
    if out_path.suffix.lower().lstrip(".") != fmt:
        out_path = out_path.with_suffix(f".{fmt}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(data)
    return str(out_path)


def _reference_png(path: str) -> bytes:
    """The reference picture as PNG bytes: a GIF's first frame, anything else re-encoded."""
    data = Path(path).read_bytes()
    if not _HAS_PIL:
        if data[:6] in (b"GIF87a", b"GIF89a"):
            raise BackendError("a GIF reference image needs Pillow to extract its first frame")
        return data
    img = Image.open(io.BytesIO(data))
    img.seek(0)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


def _workflow_checkpoint(cfg: dict) -> str | None:
    """Checkpoint name the configured ComfyUI workflow loads, so prompt.build() can add the
    tags a Pony-family model needs. Unreadable or absent workflow -> None (the backend's own
    config check reports that problem properly)."""
    path = cfg.get("comfyui_workflow")
    if not path:
        return None
    try:
        return prompt.checkpoint_from_workflow(json.loads(Path(path).read_text()))
    except (OSError, ValueError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a profile image via a backend")
    parser.add_argument("--backend", required=True, choices=["chatgpt", "grok", "grok-cli", "comfyui", "mock"])
    parser.add_argument("--prompt-file", required=True)
    parser.add_argument("--negative-file")
    parser.add_argument("--nsfw", action="store_true")
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--width", type=int, default=1024)
    parser.add_argument("--height", type=int, default=1024)
    parser.add_argument("--workflow", help="override comfyui_workflow path (e.g. a freshly authored one)")
    parser.add_argument("--style-preset", help="optional short style clause, e.g. 'anime style'")
    parser.add_argument("--costume", help="outfit description: generate the persona wearing this")
    parser.add_argument(
        "--reference-image",
        help="the persona's base still; with --costume, edited so the face stays identical",
    )
    parser.add_argument("--edit-workflow", help="override comfyui_edit_workflow path")
    args = parser.parse_args()
    if args.reference_image and not args.costume:
        parser.error("--reference-image is only used with --costume")

    try:
        raw_positive = _read_text(args.prompt_file)
        raw_negative = _read_text(args.negative_file)

        cfg = config.resolve(
            args.backend,
            {"comfyui_workflow": args.workflow, "comfyui_edit_workflow": args.edit_workflow},
        )
        backend_cls = get_backend(args.backend)
        backend = backend_cls(cfg)

        method = "generate"
        source = None
        if args.costume:
            if args.reference_image and getattr(backend, "supports_edit", False):
                method = "edit"
                source = _reference_png(args.reference_image)
                raw_positive = prompt.costume_edit_instruction(args.costume)
            else:
                method = "seed"
                raw_positive = ", ".join(
                    t for t in (raw_positive, f"wearing {args.costume.strip()}") if t
                )

        positive, negative = prompt.build(
            raw_positive,
            raw_negative,
            nsfw=args.nsfw,
            style_preset=args.style_preset,
            backend=args.backend,
            checkpoint=_workflow_checkpoint(cfg) if (args.backend == "comfyui" and method != "edit") else None,
        )

        spec = PromptSpec(
            positive=positive,
            negative=negative,
            nsfw=args.nsfw,
            seed=args.seed,
            width=args.width,
            height=args.height,
            source_image=source,
        )

        result = backend.edit_image(spec) if method == "edit" else backend.generate_image(spec)

        out_path = Path(args.out)
        if _HAS_PIL:
            actual_path, final_width, final_height = _save_squared(result.data, out_path)
        else:
            actual_path = _save_raw(result.data, result.format, out_path)
            # Without Pillow we cannot decode the real dimensions or crop to square; only trust
            # the backend's reported size when the backend actually controls it (Grok reports
            # None/None for exactly this reason -- see backends/grok.py).
            final_width, final_height = result.width, result.height

        print(
            json.dumps(
                {
                    "path": actual_path,
                    "backend": result.backend,
                    "model": result.model,
                    "seed": result.seed,
                    "width": final_width,
                    "height": final_height,
                    "positive_prompt": positive,
                    "negative_prompt": negative,
                    "method": method,
                    **({"face_may_drift": True} if method == "seed" else {}),
                }
            )
        )
        return 0
    except (BackendError, ConfigError, NotSupported, OSError) as e:
        print(json.dumps({"error": str(e)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
