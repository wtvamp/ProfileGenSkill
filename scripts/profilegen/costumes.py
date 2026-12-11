"""A persona's costumes: the same person, face and seed in different outfits.

Every persona has the implicit costume ``default``, its base outfit, made of the pictures
``variants.paths()`` already knows (``image_sfw``/``image_nsfw``, legacy shapes included). Extra
costumes live in a sidecar JSON manifest that the profile's top-level ``costumes:`` key points to
(root-relative, like every other path in a profile). The manifest is kept out of the frontmatter
because ``frontmatter.parse_flat_yaml`` only reads one level of nesting, and a catalog of costumes,
each with its own pictures, needs two.

``base`` is a snapshot of the base outfit's pictures, taken when the manifest is created. It is
what keeps ``default`` findable once ``image:`` has moved onto a costume: in a profile written
before ``image_sfw`` existed, ``image:`` was the only record of the base picture::

    {"schema_version": 1,
     "base": {"image_sfw": "...", "image_nsfw": null, "still_sfw": "...", "still_nsfw": null},
     "costumes": {"pirate": {"description": "...", "image_sfw": "...", "still_sfw": "...",
                             "image_nsfw": null, "still_nsfw": null, "prompt": "...",
                             "seed": 1, "method": "edit", "created_at": "..."}}}

A costume can have a SFW picture, an NSFW one, or both, so costume and variant are independent
axes. ``display.costume`` records which costume is on screen and ``display.variant`` which of its
pictures. Switching costume **never changes the variant on its own**: a costume that lacks the
active variant is refused, and ``pick_random`` only picks among costumes that have it. That keeps
the skill's standing rule that an NSFW picture is never shown unasked.

``image:`` and the body's picture link always point at the selected costume and variant (see
``apply``), so a generic profile reader that knows nothing about costumes still shows the right
picture.
"""
from __future__ import annotations

import difflib
import json
import random as _random
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import frontmatter, storage, variants

DEFAULT = "default"
RANDOM = "random"
# Words that would let every costume match a query like "the one with the hat".
_STOPWORDS = {
    "the", "one", "with", "and", "her", "his", "their", "outfit", "costume", "wearing", "in",
    "a", "an", "of", "on", "that", "this", "look", "style", "put", "some", "into", "for",
}


@dataclass
class Costume:
    name: str
    description: str = ""
    sfw: str | None = None
    nsfw: str | None = None
    still_sfw: str | None = None
    still_nsfw: str | None = None
    meta: dict = field(default_factory=dict)

    def path(self, variant: str) -> str | None:
        return self.nsfw if variants.normalize(variant) == variants.NSFW else self.sfw

    def variants(self) -> list[str]:
        return [v for v in variants.VARIANTS if self.path(v)]


def normalize_name(name: object) -> str:
    """A costume name as stored: the slug form, with ``off``/empty meaning the base outfit."""
    if not isinstance(name, str) or not name.strip() or name.strip().lower() in ("off", "none"):
        return DEFAULT
    return storage.slugify(name.strip())


def manifest_path(fields: dict, root: Path) -> Path | None:
    """Where this persona's costume manifest lives, or None when it has no ``costumes:`` key."""
    stored = fields.get("costumes")
    if not stored or not isinstance(stored, str):
        return None
    path = Path(stored)
    return path if path.is_absolute() else Path(root) / path


def load_manifest(path: Path | None) -> dict:
    """The manifest as a dict, or an empty one when it's absent or unreadable."""
    if path is None:
        return {"schema_version": 1, "costumes": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema_version": 1, "costumes": {}}
    if not isinstance(data, dict) or not isinstance(data.get("costumes"), dict):
        return {"schema_version": 1, "costumes": {}}
    return data


def catalog(fields: dict, root: Path) -> dict[str, Costume]:
    """Every costume this persona has, ``default`` first. A missing or broken manifest leaves
    just ``default``: the persona keeps displaying as it did before costumes existed."""
    manifest = load_manifest(manifest_path(fields, root))
    snapshot = manifest.get("base") if isinstance(manifest.get("base"), dict) else None
    if snapshot:
        base = {v: snapshot.get(f"image_{v}") for v in variants.VARIANTS if snapshot.get(f"image_{v}")}
    else:
        base = variants.paths(fields)
    result = {
        DEFAULT: Costume(
            DEFAULT,
            "the base outfit",
            sfw=base.get(variants.SFW),
            nsfw=base.get(variants.NSFW),
            still_sfw=(snapshot or {}).get("still_sfw") or None,
            still_nsfw=(snapshot or {}).get("still_nsfw") or None,
        )
    }
    for name, entry in manifest["costumes"].items():
        if not isinstance(entry, dict) or name == DEFAULT:
            continue
        result[name] = Costume(
            name,
            str(entry.get("description") or ""),
            sfw=entry.get("image_sfw") or None,
            nsfw=entry.get("image_nsfw") or None,
            still_sfw=entry.get("still_sfw") or None,
            still_nsfw=entry.get("still_nsfw") or None,
            meta=entry,
        )
    return result


def current(fields: dict) -> str:
    """The costume ``display.costume`` asks for (``default`` when unset)."""
    display = fields.get("display") if isinstance(fields.get("display"), dict) else {}
    return normalize_name(display.get("costume"))


def shuffle_enabled(fields: dict) -> bool:
    display = fields.get("display") if isinstance(fields.get("display"), dict) else {}
    return bool(display.get("costume_shuffle", False))


# --- matching -------------------------------------------------------------------------------

@dataclass
class Match:
    kind: str
    """``exact``, ``unique``, ``ambiguous`` or ``none``."""
    name: str | None
    """The costume matched, for ``exact``/``unique``."""
    candidates: list[str]
    """Best-first candidates, for ``ambiguous``/``none`` (every costume when nothing scored)."""


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 1 and t not in _STOPWORDS}


def _prefer_variant(names: list[str], cat: dict[str, Costume], variant: str | None) -> list[str]:
    """Narrow ``names`` to the ones that have ``variant``, when that leaves any."""
    if not variant:
        return names
    having = [n for n in names if cat[n].path(variant)]
    return having or names


def match(query: str, cat: dict[str, Costume], variant: str | None = None) -> Match:
    """Find the costume a natural-language ``query`` means.

    Tiers, first hit wins: exact name (slugified), substring of a name or description, then a
    score of shared words plus name similarity. A tie that only one costume with the active
    ``variant`` is in goes to that one. Anything still ambiguous comes back as candidates for the
    caller (Claude, via /display-profile) to choose between by meaning.
    """
    raw = (query or "").strip().lower()
    if not raw:
        return Match("none", None, list(cat))
    slug = normalize_name(raw)
    if slug in cat:
        return Match("exact", slug, [slug])

    substring = [n for n, c in cat.items() if raw in n.replace("-", " ") or raw in n or raw in c.description.lower()]
    substring = _prefer_variant(substring, cat, variant)
    if len(substring) == 1:
        return Match("unique", substring[0], substring)
    if len(substring) > 1:
        return Match("ambiguous", None, substring)

    words = _tokens(raw)
    scores: dict[str, float] = {}
    for name, costume in cat.items():
        overlap = len(words & _tokens(f"{name.replace('-', ' ')} {costume.description}"))
        similarity = difflib.SequenceMatcher(None, slug, name).ratio()
        score = overlap + (similarity if similarity >= 0.6 else 0.0)
        if score > 0:
            scores[name] = score
    if not scores:
        return Match("none", None, list(cat))

    ranked = sorted(scores, key=lambda n: scores[n], reverse=True)
    top = [n for n in ranked if scores[n] == scores[ranked[0]]]
    top = _prefer_variant(top, cat, variant)
    if len(top) == 1:
        return Match("unique", top[0], ranked)
    return Match("ambiguous", None, ranked)


def pick_random(
    cat: dict[str, Costume], variant: str, current_name: str | None = None, rng=_random
) -> str | None:
    """A random costume that has a picture for ``variant``, avoiding ``current_name`` when any
    other choice exists. None when no costume has that variant."""
    pool = [n for n, c in cat.items() if c.path(variant)]
    others = [n for n in pool if n != current_name]
    pool = others or pool
    return rng.choice(pool) if pool else None


def with_variant(cat: dict[str, Costume], variant: str) -> list[str]:
    return [n for n, c in cat.items() if c.path(variant)]


# --- resolution -----------------------------------------------------------------------------

@dataclass
class Resolution:
    requested_costume: str
    costume: str
    """The costume actually used: ``requested_costume``, or ``default`` when that one is unknown."""
    requested: str
    variant: str | None
    path: str | None
    fell_back: bool
    """The requested variant had no picture in this costume and the other one was used."""
    costume_fell_back: bool


def resolve(
    fields: dict, root: Path, costume: str | None = None, variant: str | None = None
) -> Resolution:
    """Pick the picture to draw: ``costume``/``variant`` when given, else the stored ones.

    An unknown costume falls back to ``default``; a variant the costume lacks falls back to the
    one it has, exactly as ``variants.resolve`` does for a persona with no costumes.
    """
    cat = catalog(fields, root)
    requested_costume = normalize_name(costume) if costume else current(fields)
    name = requested_costume if requested_costume in cat else DEFAULT
    requested = variants.normalize(variant) if variant else variants.stored_variant(fields)
    chosen = cat[name]

    if chosen.path(requested):
        return Resolution(requested_costume, name, requested, requested, chosen.path(requested),
                          False, name != requested_costume)
    other = variants.other(requested)
    if chosen.path(other):
        return Resolution(requested_costume, name, requested, other, chosen.path(other),
                          True, name != requested_costume)
    return Resolution(requested_costume, name, requested, None, None, False, name != requested_costume)


def missing_reason(cat: dict[str, Costume], fields: dict, costume: str, variant: str) -> str:
    """Why ``costume`` can't be shown as ``variant``, naming the costumes that can."""
    if costume == DEFAULT and len(cat) == 1:
        return variants.missing_reason(fields, variant)
    having = with_variant(cat, variant)
    other = variants.other(variant)
    if costume in cat and cat[costume].path(other):
        # Switch both at once: the user explicitly picks the other variant, so nothing is shown
        # unasked, and a costume that has only that variant is never a dead end.
        switch = "on" if other == variants.NSFW else "off"
        both = (
            f" To wear it as its {other} picture, switch both at once: "
            f"/display-profile costume {costume} nsfw {switch} "
            f"(toggle_display.py --costume {costume} --variant {other})."
        )
    else:
        both = ""
    hint = f"costumes with a {variant} picture: {', '.join(having)}" if having else (
        f"no costume has a {variant} picture"
    )
    return f"costume '{costume}' has no {variant} picture -- {hint}.{both}"


# --- writing --------------------------------------------------------------------------------

def apply(
    persona,
    *,
    costume: str | None = None,
    variant: str | None = None,
    display_flags: dict | None = None,
) -> dict:
    """Write a selection into ``persona``'s markdown file and return its updated fields.

    ``costume``/``variant`` (either may be None, meaning "keep the stored one") are stored in
    ``display:`` and ``image:`` plus the body's picture link are pointed at that picture.
    ``display_flags`` holds any other ``set_display_flags`` keyword (image/name/autostart/...).
    The caller has already checked that the chosen costume has the chosen variant; a
    ``ValueError`` here means the file itself couldn't be edited.

    ``persona`` is a ``discovery.DiscoveredPersona``.
    """
    text = persona.markdown_path.read_text(encoding="utf-8")
    region = None
    if persona.embedded:
        region = frontmatter.block_span(text, persona.slug)
        if region is None:
            raise ValueError(f"could not locate marker block for slug {persona.slug}")

    flags = dict(display_flags or {})
    if costume is not None:
        flags["costume"] = costume
    if variant is not None:
        flags["variant"] = variant
    new_text = frontmatter.set_display_flags(text, region=region, **flags)

    if costume is not None or variant is not None:
        fields = persona.fields
        cat = catalog(fields, persona.root)
        target_costume = costume if costume is not None else current(fields)
        target_costume = target_costume if target_costume in cat else DEFAULT
        target_variant = variant if variant is not None else variants.stored_variant(fields)
        path = cat[target_costume].path(target_variant)
        if path is None:
            raise ValueError(f"costume '{target_costume}' has no {target_variant} picture")

        # A two-variant persona written before `image_sfw` existed keeps its SFW path only in
        # `image`, which is about to move -- record it under `image_sfw` first.
        base = cat[DEFAULT]
        migrate_sfw = base.sfw if (base.sfw and base.nsfw and not fields.get("image_sfw")) else None

        if persona.embedded:
            region = frontmatter.block_span(new_text, persona.slug)
        # Body links are matched in both forms: file-relative is what's written now, and
        # root-relative is what profiles written before that carry.
        known = [str(fields.get("image") or "")]
        for c in cat.values():
            known.extend(p for p in (c.sfw, c.nsfw) if p)
        new_text = frontmatter.set_active_image(
            new_text,
            path,
            replaces=(
                *known,
                *(storage.markdown_link(persona.root, persona.markdown_path, p) for p in known),
            ),
            image_sfw=migrate_sfw,
            link=storage.markdown_link(persona.root, persona.markdown_path, path),
            region=region,
        )

    persona.markdown_path.write_text(new_text, encoding="utf-8")
    if persona.embedded:
        return frontmatter.extract_embedded_block(new_text, persona.slug) or {}
    return frontmatter.extract_frontmatter(new_text) or {}


def describe(cat: dict[str, Costume], selected: str | None = None) -> list[dict]:
    """The catalog as JSON-able rows, for ``--list-costumes`` and ambiguous-match candidates."""
    return [
        {
            "name": c.name,
            "description": c.description,
            "variants": c.variants(),
            **({"selected": c.name == selected} if selected is not None else {}),
        }
        for c in cat.values()
    ]
