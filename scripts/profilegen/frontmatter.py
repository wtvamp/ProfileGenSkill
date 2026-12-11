"""Minimal, dependency-free reader for profile-gen's own generated markdown.

Not a general YAML parser -- it only understands the flat / one-level-nested subset that
`render.py`'s templates ever produce (see that module's docstring): top-level ``key: value``
lines, and a top-level key with no value followed by indented ``  key: value`` lines becoming one
level of nested dict. That is exactly what `templates/*.j2` emit for a profile's frontmatter
(``generation:``, ``display:``), so this is good enough to read back what this project writes --
it is not meant to survive hand-edited YAML that strays outside that shape.

Scalars coerce to string (quoted), bool (``true``/``false``), ``None`` (``null``/empty), or int
(anything else that parses as one, e.g. ``seed: 42``) -- otherwise the raw text is kept as a
plain string.
"""
from __future__ import annotations

import re

_TOP_KV_RE = re.compile(r"^([a-zA-Z0-9_]+):\s*(.*)$")
_NESTED_KV_RE = re.compile(r"^\s{2,}([a-zA-Z0-9_]+):\s*(.*)$")
_MARKER_RE = re.compile(r"<!-- profile-gen:start slug=([a-z0-9-]+) -->")
_IMPORT_RE = re.compile(r"^@(.+)$", re.MULTILINE)


def _coerce(raw: str) -> object:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1]
    if raw == "true":
        return True
    if raw == "false":
        return False
    if raw in ("null", ""):
        return None
    try:
        return int(raw)
    except ValueError:
        return raw


def parse_flat_yaml(text: str) -> dict:
    """Parse the flat/one-level-nested YAML subset described above into a dict."""
    result: dict = {}
    current_parent: str | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        nested = _NESTED_KV_RE.match(line)
        if nested and current_parent is not None:
            result[current_parent][nested.group(1)] = _coerce(nested.group(2))
            continue
        top = _TOP_KV_RE.match(line)
        if top:
            key, value = top.group(1), top.group(2)
            if value.strip() == "":
                result[key] = {}
                current_parent = key
            else:
                result[key] = _coerce(value)
                current_parent = None
    return result


def extract_frontmatter(markdown_text: str) -> dict | None:
    """Parse the ``---\\n...\\n---`` YAML frontmatter block at the top of a standalone
    profile-gen markdown file. Returns None if there is no such block."""
    if not markdown_text.startswith("---"):
        return None
    parts = markdown_text.split("---", 2)
    if len(parts) < 3:
        return None
    return parse_flat_yaml(parts[1])


def find_marker_slugs(claude_md_text: str) -> list[str]:
    """All profile-gen marker-block slugs present in a CLAUDE.md, in file order."""
    return _MARKER_RE.findall(claude_md_text)


def _block(claude_md_text: str, slug: str) -> str | None:
    start = f"<!-- profile-gen:start slug={slug} -->"
    end = f"<!-- profile-gen:end slug={slug} -->"
    if start not in claude_md_text:
        return None
    return claude_md_text.split(start, 1)[1].split(end, 1)[0]


def extract_ref_import(claude_md_text: str, slug: str) -> str | None:
    """The ``@<path>`` import line inside a claude-md-ref marker block for ``slug``, or None."""
    block = _block(claude_md_text, slug)
    if block is None:
        return None
    match = _IMPORT_RE.search(block)
    return match.group(1).strip() if match else None


def extract_embedded_block(claude_md_text: str, slug: str) -> dict | None:
    """Parse the fenced ```yaml block inside a claude-md (fully inlined) marker block for
    ``slug``. Returns None if that block, or its fenced YAML, isn't present."""
    block = _block(claude_md_text, slug)
    if block is None or "```yaml" not in block:
        return None
    fenced = block.split("```yaml", 1)[1].split("```", 1)[0]
    return parse_flat_yaml(fenced)


def block_span(claude_md_text: str, slug: str) -> tuple[int, int] | None:
    """Character-offset ``(start, end)`` span of the ``<!-- profile-gen:start slug=... -->``
    ... ``<!-- profile-gen:end ... -->`` marker block for ``slug`` (markers included), or None if
    not present. Used to confine an edit (see ``set_display_flags``) to one persona's own region
    of a CLAUDE.md that may hold more than one embedded persona."""
    start_marker = f"<!-- profile-gen:start slug={slug} -->"
    end_marker = f"<!-- profile-gen:end slug={slug} -->"
    start_idx = claude_md_text.find(start_marker)
    if start_idx == -1:
        return None
    end_idx = claude_md_text.find(end_marker, start_idx)
    if end_idx == -1:
        return None
    return start_idx, end_idx + len(end_marker)


_DISPLAY_BLOCK_RE = re.compile(r"^display:[ \t]*\n((?:[ \t]+\S[^\n]*\n)*)", re.MULTILINE)
_DISPLAY_KEY_RE = re.compile(r"^([ \t]+)([A-Za-z0-9_]+):[ \t]*(.*)$")


def _display_value(value: bool | str) -> str:
    """YAML spelling for a display flag: lowercase booleans, plain unquoted strings."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def set_display_flags(
    text: str,
    *,
    image: bool | None = None,
    name: bool | None = None,
    autostart: bool | None = None,
    variant: str | None = None,
    follow_cwd: bool | None = None,
    costume: str | None = None,
    costume_shuffle: bool | None = None,
    region: tuple[int, int] | None = None,
) -> str:
    """Set ``display.image``/``display.name``/``display.autostart``/``display.follow_cwd`` booleans, and/or the
    ``display.variant`` string (``sfw``/``nsfw``), the ``display.costume`` name and the
    ``display.costume_shuffle`` boolean, in place. Only the keys actually passed (not
    ``None``) are changed; passing none is a no-op.

    Works on the ``display:`` block as a block rather than matching a fixed key order, so it
    neither breaks when keys are added nor cares how they're ordered -- and a key the block
    doesn't have yet (a profile written before ``autostart`` existed) is appended rather than
    treated as an error.

    ``region`` confines the edit to that ``(start, end)`` character slice of ``text`` -- pass
    ``frontmatter.block_span(text, slug)`` when ``text`` is a CLAUDE.md that may hold more than
    one embedded persona's block, so a different persona's ``display:`` is never touched.
    Omit it for a persona's own standalone markdown file, which has exactly one such block.

    Raises ``ValueError`` if no ``display:`` block is found within the target region.
    """
    updates = {
        key: value
        for key, value in (
            ("image", image),
            ("name", name),
            ("autostart", autostart),
            ("variant", variant),
            ("follow_cwd", follow_cwd),
            ("costume", costume),
            ("costume_shuffle", costume_shuffle),
        )
        if value is not None
    }
    if not updates:
        return text

    start, end = region if region is not None else (0, len(text))
    segment = text[start:end]

    match = _DISPLAY_BLOCK_RE.search(segment)
    if match is None:
        raise ValueError("no display: block found in the target region")

    body_lines = match.group(1).splitlines(keepends=True)
    indent = "  "
    rewritten: list[str] = []
    seen: set[str] = set()

    for line in body_lines:
        key_match = _DISPLAY_KEY_RE.match(line.rstrip("\n"))
        if key_match:
            indent = key_match.group(1)
        if key_match and key_match.group(2) in updates:
            key = key_match.group(2)
            seen.add(key)
            rewritten.append(f"{indent}{key}: {_display_value(updates[key])}\n")
        else:
            rewritten.append(line)

    for key, value in updates.items():
        if key not in seen:
            rewritten.append(f"{indent}{key}: {_display_value(value)}\n")

    new_segment = (
        segment[: match.start(1)] + "".join(rewritten) + segment[match.end(1) :]
    )
    return text[:start] + new_segment + text[end:]


_TOP_IMAGE_RE = re.compile(r"^image:[ \t]*[^\n]*$", re.MULTILINE)
_TOP_IMAGE_SFW_RE = re.compile(r"^image_sfw:[ \t]*[^\n]*$", re.MULTILINE)
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]*)\)")


def set_active_image(
    text: str,
    path: str,
    *,
    replaces: tuple[str, ...] = (),
    image_sfw: str | None = None,
    link: str | None = None,
    region: tuple[int, int] | None = None,
) -> str:
    """Point the persona's picture at ``path``: the top-level ``image:`` key and every markdown
    picture link (``![alt](...)``) whose target is one of ``replaces`` -- the persona's known
    variant paths, so an unrelated picture elsewhere in the file is never touched.

    This is what makes a variant switch visible to a generic profile reader, which knows nothing
    of ``image_nsfw``/``display.variant`` and just shows ``image:`` or the body's picture.

    ``image_sfw``, when given and the target region has no ``image_sfw:`` key yet, is inserted
    directly after ``image:`` -- the one-time migration of a profile written before ``image``
    started tracking the selected variant, so the SFW path isn't lost when ``image`` moves off it.

    ``link``, when given, is what the picture links are pointed at instead of ``path``: ``image:``
    is relative to the project root, but a body link resolves against the file's own directory
    (see ``storage.markdown_link``), so the two differ for any profile not at the root.

    ``region`` confines the edit exactly as for ``set_display_flags``. Raises ``ValueError`` if
    the region has no top-level ``image:`` key.
    """
    start, end = region if region is not None else (0, len(text))
    segment = text[start:end]

    if _TOP_IMAGE_RE.search(segment) is None:
        raise ValueError("no top-level image: key found in the target region")

    def _image_line(_match: re.Match) -> str:
        line = f'image: "{path}"'
        if image_sfw is not None and _TOP_IMAGE_SFW_RE.search(segment) is None:
            line += f'\nimage_sfw: "{image_sfw}"'
        return line

    segment = _TOP_IMAGE_RE.sub(_image_line, segment, count=1)

    known = {r for r in replaces if r}

    def _link(match: re.Match) -> str:
        if match.group(2) in known:
            return f"![{match.group(1)}]({link or path})"
        return match.group(0)

    segment = _MD_IMAGE_RE.sub(_link, segment)
    return text[:start] + segment + text[end:]


def set_top_level_key(
    text: str,
    key: str,
    value: str,
    *,
    after: tuple[str, ...] = ("image_nsfw", "image_sfw", "image"),
    region: tuple[int, int] | None = None,
) -> str:
    """Set the top-level string ``key: "value"`` in place, or insert it if it's missing.

    A new key goes directly after the first of ``after`` the region has, which keeps related keys
    together (``costumes:`` sits beside the picture keys). ``region`` confines the edit as for
    ``set_display_flags``. Raises ``ValueError`` if the key is missing and none of ``after`` is
    present either.
    """
    start, end = region if region is not None else (0, len(text))
    segment = text[start:end]
    line = f'{key}: "{value}"'

    existing = re.compile(rf"^{re.escape(key)}:[ \t]*[^\n]*$", re.MULTILINE)
    if existing.search(segment):
        segment = existing.sub(lambda _m: line, segment, count=1)
        return text[:start] + segment + text[end:]

    for anchor in after:
        anchor_re = re.compile(rf"^{re.escape(anchor)}:[ \t]*[^\n]*$", re.MULTILINE)
        found = anchor_re.search(segment)
        if found:
            segment = segment[: found.end()] + "\n" + line + segment[found.end() :]
            return text[:start] + segment + text[end:]
    raise ValueError(f"no place to insert {key}: none of {', '.join(after)} found")
