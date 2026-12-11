#!/usr/bin/env python3
"""CLI: flip a persona's stored display preferences (image/name/autostart/follow_cwd/variant/costume) in place.

Discovers personas the same way show_profile.py does (via the profile-gen marker blocks of the
nearest CLAUDE.md at or above <root> that has any) and edits whichever markdown file that persona's content actually lives in --
persona.md/profiles/<slug>/<slug>.md for claude-md-ref, or the right slug's own marker-delimited
region inside CLAUDE.md itself for a fully-embedded (claude-md) persona. Only the display: block
is touched; nothing else in the file is regenerated or reformatted. A `.claude/PERSONA.MD` with
the same `name` (the persona file some companion apps read) is edited alongside it -- see `_twins`.

At least one of --image/--name/--autostart/--variant is required. --image/--name control what is
drawn; --autostart controls whether a SessionStart hook shows this persona on its own, which is a
separate question -- a persona can stay quiet at startup while still displaying when asked for.
--variant sfw|nsfw|toggle picks which of the persona's two pictures is shown (`image_sfw` or
`image_nsfw`); `toggle` flips whichever is stored now. The switch also rewrites the profile's
`image:` key and its body picture link to the selected file, so any other program reading the
profile -- one that knows nothing of variants -- shows the same picture. Switching to a variant
the persona has no picture for is refused rather than silently ignored, so `/display-profile nsfw
on` against a persona with no NSFW picture says so.

--costume <query>|random|default picks which outfit is worn (see profilegen/costumes.py): a name or
any natural-language description, matched against each costume's name and description. A match
that isn't unambiguous is refused with the candidates listed, so the caller can choose by meaning
and run again with the exact name. Switching costume never changes the variant: a costume with no
picture for the active variant is refused, and `random` only picks among those that have one.
--costume-shuffle on|off sets whether the SessionStart hook puts on a random costume each session.
--list-costumes prints the catalog and changes nothing.

A persona written before a flag existed simply has it appended to its display: block. Prints one
JSON object per persona changed: {"slug", "markdown_path", "display": {...}}, or
{"error": "..."} (nonzero exit) if nothing was found to change.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from profilegen import costumes, discovery, variants  # noqa: E402


def _fail(message: str, **extra) -> None:
    print(json.dumps({"error": message, **extra}))
    sys.exit(1)


def _onoff(value: str | None) -> bool | None:
    return (value == "on") if value else None


def _target(persona, args) -> tuple[str | None, str | None]:
    """The (costume, variant) to store for ``persona``, or (None, None) when neither changes.
    Exits with an error when the request can't be honoured."""
    fields = persona.fields
    cat = costumes.catalog(fields, persona.root)
    current_costume = costumes.current(fields)
    if current_costume not in cat:
        current_costume = costumes.DEFAULT
    current_variant = variants.stored_variant(fields)

    variant = None
    if args.variant:
        variant = variants.other(current_variant) if args.variant == "toggle" else args.variant
    active_variant = variant or current_variant

    costume = None
    if args.costume:
        query = args.costume.strip()
        if query.lower() == costumes.RANDOM:
            costume = costumes.pick_random(cat, active_variant, current_costume)
            if costume is None:
                _fail(f"{persona.slug} has no costume with a {active_variant} picture")
        elif costumes.normalize_name(query) == costumes.DEFAULT:
            costume = costumes.DEFAULT
        else:
            found = costumes.match(query, cat, active_variant)
            if found.name is None:
                rows = [r for r in costumes.describe(cat) if r["name"] in found.candidates]
                rows.sort(key=lambda r: found.candidates.index(r["name"]))
                verdict = "matches more than one costume" if found.kind == "ambiguous" else "matches no costume"
                _fail(
                    f"{persona.slug}: '{query}' {verdict}; pick one by name",
                    slug=persona.slug, match=found.kind, candidates=rows,
                )
            costume = found.name

    target_costume = costume or current_costume
    if (costume or variant) and not cat[target_costume].path(active_variant):
        _fail(f"{persona.slug} {costumes.missing_reason(cat, fields, target_costume, active_variant)}")
    return costume, variant


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", default=".", help="project root to discover personas under (default: cwd)"
    )
    parser.add_argument(
        "--slug", help="only touch the persona with this slug (default: all discovered personas)"
    )
    parser.add_argument("--image", choices=["on", "off"])
    parser.add_argument("--name", choices=["on", "off"])
    parser.add_argument(
        "--autostart",
        choices=["on", "off"],
        help="whether a SessionStart hook shows this persona automatically",
    )
    parser.add_argument(
        "--follow-cwd",
        choices=["on", "off"],
        help="whether the badge switches to another persona when the session cd's into its folder",
    )
    parser.add_argument(
        "--variant",
        choices=["sfw", "nsfw", "toggle"],
        help="which picture to show: the SFW one, the NSFW one, or flip to the other",
    )
    parser.add_argument(
        "--costume",
        help="which outfit to wear: a costume name or description, 'random', or 'default'",
    )
    parser.add_argument(
        "--costume-shuffle",
        choices=["on", "off"],
        help="whether the SessionStart hook puts on a random costume every session",
    )
    parser.add_argument(
        "--list-costumes", action="store_true", help="print each persona's costumes; changes nothing"
    )
    args = parser.parse_args()

    changes = (args.image, args.name, args.autostart, args.follow_cwd, args.variant, args.costume,
               args.costume_shuffle)
    if not args.list_costumes and all(v is None for v in changes):
        _fail(
            "nothing to do: pass --image, --name, --autostart, --follow-cwd and/or --costume-shuffle "
            "as on|off, --variant as sfw|nsfw|toggle, --costume NAME|random|default, or --list-costumes"
        )
        return

    root = Path(args.root).resolve()
    personas = discovery.discover_nearest(root)
    if args.slug:
        personas = [p for p in personas if p.slug == args.slug]

    if not personas:
        _fail("no persona found (is CLAUDE.md missing a profile-gen block, or --slug wrong?)")
        return

    if args.list_costumes:
        for persona in personas:
            cat = costumes.catalog(persona.fields, persona.root)
            current_costume = costumes.current(persona.fields)
            print(json.dumps({
                "slug": persona.slug,
                "costume": current_costume if current_costume in cat else costumes.DEFAULT,
                "variant": variants.stored_variant(persona.fields),
                "costume_shuffle": costumes.shuffle_enabled(persona.fields),
                "costumes": costumes.describe(cat, current_costume),
            }))
        return

    flags = {
        key: value
        for key, value in (
            ("image", _onoff(args.image)),
            ("name", _onoff(args.name)),
            ("autostart", _onoff(args.autostart)),
            ("follow_cwd", _onoff(args.follow_cwd)),
            ("costume_shuffle", _onoff(args.costume_shuffle)),
        )
        if value is not None
    }

    # Decide every persona's target before writing any, so a refusal leaves nothing half-done.
    plans = [(persona, *_target(persona, args)) for persona in personas]

    results = []
    for persona, costume, variant in plans:
        for target in (persona, *discovery.twins([persona])):
            if target is not persona and target.markdown_path.resolve() in {
                p.markdown_path.resolve() for p in personas
            }:
                continue
            if target is not persona and persona.fields.get("costumes"):
                # The twin knows nothing of the costume manifest; read it through the primary's.
                target = dataclasses.replace(
                    target, fields={**target.fields, "costumes": persona.fields["costumes"]}
                )
            try:
                updated = costumes.apply(target, costume=costume, variant=variant, display_flags=flags)
            except (OSError, ValueError) as e:
                _fail(f"{target.markdown_path}: {e}")
                return
            results.append(
                {
                    "slug": target.slug,
                    "markdown_path": str(target.markdown_path),
                    "display": updated.get("display", {}),
                }
            )

    for result in results:
        print(json.dumps(result))


if __name__ == "__main__":
    main()
