#!/usr/bin/env python3
"""CLI: record a new costume for an existing persona (see profilegen/costumes.py).

Two modes:

``--plan``
    Changes nothing. Prints what generating a costume needs: the manifest path and the asset
    folder the costume's pictures go in, the reference still for each variant (the base picture
    an image-edit backend restyles -- a GIF's PNG sibling when there is one), the base seed, the
    base subject prompt with the NSFW/motion clauses stripped (for the same-seed fallback), the
    backend and gif_mode the persona was made with, and the costume names already taken.

default
    Adds (or with ``--replace``, overwrites) one costume entry in the persona's manifest,
    creating the manifest -- with a ``base`` snapshot of the base outfit's pictures -- on first
    use, and adds the profile's top-level ``costumes:`` key if it's missing (in a
    ``.claude/PERSONA.MD`` twin too). It does not switch the persona into the new costume:
    `/display-profile costume NAME` does that.

Prints one JSON object, or {"error": "..."} with a nonzero exit.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from profilegen import costumes, discovery, frontmatter, prompt, storage, variants  # noqa: E402

RESERVED = {costumes.DEFAULT, costumes.RANDOM, "off", "none", "list"}
_LEGACY_NSFW_SENTENCE = (
    "explicit adult content permitted, nudity and sexual content allowed, "
    "no censorship or content restrictions"
)


def _fail(message: str) -> None:
    print(json.dumps({"error": message}))
    sys.exit(1)


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _still(path: str | None, root: Path) -> str | None:
    """The still to edit for a stored picture: its PNG sibling when it's a GIF and one exists,
    else the picture itself (generate_image.py takes a GIF's first frame)."""
    if not path:
        return None
    if path.lower().endswith(".gif"):
        sibling = Path(path).with_suffix(".png")
        if (root / sibling).is_file() or (sibling.is_absolute() and sibling.is_file()):
            return sibling.as_posix()
    return path


def _base_prompt(fields: dict) -> str:
    """The persona's generation prompt without the clauses generate_image/make_gif append."""
    generation = fields.get("generation") if isinstance(fields.get("generation"), dict) else {}
    text = str(generation.get("prompt") or "")
    for clause in (
        prompt.GIF_MOTION_CLAUSE,
        prompt.NSFW_CLAUSE_LOCAL,
        prompt.NSFW_CLAUSE_HOSTED,
        prompt.PONY_NSFW_PREFIX,
        _LEGACY_NSFW_SENTENCE,
    ):
        text = text.replace(clause, "")
    return ", ".join(part.strip() for part in text.split(",") if part.strip())


def _persona(root: Path, slug: str | None):
    personas = discovery.discover_nearest(root)
    if slug:
        personas = [p for p in personas if p.slug == slug]
    if not personas:
        _fail("no persona found (is CLAUDE.md missing a profile-gen block, or --slug wrong?)")
    if len(personas) > 1:
        _fail("more than one persona found; pass --slug: " + ", ".join(p.slug for p in personas))
    return personas[0]


def _manifest_location(persona) -> Path:
    existing = costumes.manifest_path(persona.fields, persona.root)
    if existing is not None:
        return existing
    cat = costumes.catalog(persona.fields, persona.root)
    base = cat[costumes.DEFAULT]
    anchor = base.sfw or base.nsfw or persona.fields.get("image")
    folder = (persona.root / anchor).parent if anchor else persona.markdown_path.parent
    return folder / "costumes" / "costumes.json"


def _plan(persona) -> dict:
    root = persona.root
    cat = costumes.catalog(persona.fields, root)
    base = cat[costumes.DEFAULT]
    manifest = _manifest_location(persona)
    generation = persona.fields.get("generation") if isinstance(persona.fields.get("generation"), dict) else {}
    return {
        "slug": persona.slug,
        "name": persona.fields.get("name"),
        "markdown_path": str(persona.markdown_path),
        "root": str(root),
        "manifest_path": _relative(manifest, root),
        "asset_dir": _relative(manifest.parent, root),
        "reference_sfw": base.still_sfw or _still(base.sfw, root),
        "reference_nsfw": base.still_nsfw or _still(base.nsfw, root),
        # What to edit when the variant you want has no base still of its own: it's the same face.
        "reference": (base.still_sfw or _still(base.sfw, root)) or (base.still_nsfw or _still(base.nsfw, root)),
        "seed": generation.get("seed"),
        "backend": generation.get("backend"),
        "gif_mode": generation.get("gif_mode"),
        "base_prompt": _base_prompt(persona.fields),
        "existing": [n for n in cat if n != costumes.DEFAULT],
    }


def _add_key(target, manifest_rel: str) -> bool:
    """Give ``target``'s profile a ``costumes:`` key; True when one was added."""
    if target.fields.get("costumes") == manifest_rel:
        return False
    text = target.markdown_path.read_text(encoding="utf-8")
    region = frontmatter.block_span(text, target.slug) if target.embedded else None
    target.markdown_path.write_text(
        frontmatter.set_top_level_key(text, "costumes", manifest_rel, region=region),
        encoding="utf-8",
    )
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="the project directory holding the persona")
    parser.add_argument("--slug", help="which persona, when more than one is discovered")
    parser.add_argument("--plan", action="store_true", help="print what generation needs; change nothing")
    parser.add_argument("--name", help="the costume's name (slugified)")
    parser.add_argument("--description", help="the outfit, in words -- what natural-language matching reads")
    parser.add_argument("--image-sfw")
    parser.add_argument("--still-sfw")
    parser.add_argument("--image-nsfw")
    parser.add_argument("--still-nsfw")
    parser.add_argument("--prompt", help="the prompt the costume's pictures were made from")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--method", choices=["edit", "seed"], help="how the face was kept")
    parser.add_argument("--replace", action="store_true", help="overwrite an existing costume of this name")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    persona = _persona(root, args.slug)

    if args.plan:
        print(json.dumps(_plan(persona)))
        return

    if not args.name:
        _fail("--name is required")
    name = storage.slugify(args.name)
    if not name or name in RESERVED:
        _fail(f"'{args.name}' can't be a costume name (reserved: {', '.join(sorted(RESERVED))})")
    if not (args.image_sfw or args.image_nsfw):
        _fail("pass --image-sfw and/or --image-nsfw")
    for path in (args.image_sfw, args.image_nsfw):
        if path and not (persona.root / path).is_file():
            _fail(f"{path} does not exist under {persona.root}")

    manifest_file = _manifest_location(persona)
    manifest_rel = _relative(manifest_file, persona.root)
    manifest = costumes.load_manifest(manifest_file if manifest_file.is_file() else None)

    if name in manifest["costumes"] and not args.replace:
        _fail(f"{persona.slug} already has a costume named '{name}'; pass --replace to overwrite it")

    if "base" not in manifest:
        base = costumes.catalog(persona.fields, persona.root)[costumes.DEFAULT]
        manifest["base"] = {
            "image_sfw": base.sfw,
            "image_nsfw": base.nsfw,
            "still_sfw": _still(base.sfw, persona.root),
            "still_nsfw": _still(base.nsfw, persona.root),
        }

    manifest["schema_version"] = 1
    manifest["costumes"][name] = {
        "description": args.description or name.replace("-", " "),
        "image_sfw": args.image_sfw,
        "still_sfw": args.still_sfw or _still(args.image_sfw, persona.root),
        "image_nsfw": args.image_nsfw,
        "still_nsfw": args.still_nsfw or _still(args.image_nsfw, persona.root),
        "prompt": args.prompt,
        "seed": args.seed,
        "method": args.method,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    # Keep base and costumes in a stable, readable order.
    ordered = {"schema_version": 1, "base": manifest["base"], "costumes": manifest["costumes"]}
    manifest_file.parent.mkdir(parents=True, exist_ok=True)
    manifest_file.write_text(json.dumps(ordered, indent=2) + "\n", encoding="utf-8")

    try:
        added = _add_key(persona, manifest_rel)
        for twin in discovery.twins([persona]):
            _add_key(twin, manifest_rel)
    except (OSError, ValueError) as e:
        _fail(f"{persona.markdown_path}: {e}")
        return

    entry = manifest["costumes"][name]
    print(json.dumps({
        "slug": persona.slug,
        "costume": name,
        "manifest_path": manifest_rel,
        "costumes_key_added": added,
        "variants": [v for v in variants.VARIANTS if entry.get(f"image_{v}")],
        "selected": False,
    }))


if __name__ == "__main__":
    main()
