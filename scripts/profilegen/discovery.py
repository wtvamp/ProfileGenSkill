"""Shared persona discovery for show_profile.py / toggle_display.py.

Finds every persona currently auto-loaded via a project's CLAUDE.md profile-gen marker blocks,
alongside the actual markdown file each one's content (and thus its `display:` block) lives in --
a standalone `persona.md`/`profiles/<slug>/<slug>.md` for `claude-md-ref`, or CLAUDE.md itself for
a fully-embedded (`claude-md`) persona. `embedded=True` on the latter tells a caller that wants to
edit the `display:` block that it must confine the edit to that persona's own marker-delimited
region within CLAUDE.md (see `frontmatter.block_span`) -- CLAUDE.md can hold more than one
embedded persona, so an unscoped edit could touch the wrong one's block.

A session started in a subdirectory wears the persona of the nearest enclosing CLAUDE.md that
declares one (see `discover_nearest`), the same way Claude Code itself loads every ancestor
CLAUDE.md -- so `Work/clients` keeps `Work`'s persona unless its own CLAUDE.md (or one in
between) names a different one. A CLAUDE.md with no profile-gen block doesn't count.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import frontmatter


@dataclass
class DiscoveredPersona:
    slug: str
    fields: dict
    markdown_path: Path
    embedded: bool
    # The directory whose CLAUDE.md declared this persona. Its `image` fields are recorded relative
    # to this, not to wherever the session happens to have started.
    root: Path


def _load_markdown_fields(markdown_path: Path) -> dict | None:
    try:
        text = markdown_path.read_text(encoding="utf-8")
    except OSError:
        return None
    return frontmatter.extract_frontmatter(text)


def discover_personas(root: Path) -> list[DiscoveredPersona]:
    claude_md = root / "CLAUDE.md"
    if not claude_md.is_file():
        return []
    try:
        text = claude_md.read_text(encoding="utf-8")
    except OSError:
        return []

    personas: list[DiscoveredPersona] = []
    for slug in frontmatter.find_marker_slugs(text):
        ref = frontmatter.extract_ref_import(text, slug)
        if ref:
            target = root / ref
            fields = _load_markdown_fields(target)
            if fields:
                personas.append(DiscoveredPersona(slug, fields, target, embedded=False, root=root))
            continue
        embedded_fields = frontmatter.extract_embedded_block(text, slug)
        if embedded_fields:
            personas.append(DiscoveredPersona(slug, embedded_fields, claude_md, embedded=True, root=root))
    return personas


# An agent-team member is its own `claude` process carrying `--agent-name <name>` (and
# `--team-name`, `--parent-session-id`). It shares the lead's project directory, so the project's
# CLAUDE.md names the *lead's* persona -- read on its own, that put the lead's face and name on
# every member of every team. The member's own persona lives where profile-gen's `--output file`
# writes one, keyed by the same name the team gave it: profiles/<name>/<name>.md (tracked) or
# .profiles-assets/<name>/<name>.md (gitignored). A profile reader's orb resolver looks in exactly
# these two places for the same reason (CB-154), so one persona file serves both.
_AGENT_NAME = re.compile(r"--agent-name(?:=|\s+)([A-Za-z0-9._-]+)")

# For tests, and for a launcher that knows better than the process table.
AGENT_NAME_ENV = "PROFILEGEN_AGENT_NAME"


def _ancestor_args_posix(pid: int) -> list[str]:
    args = []
    for _ in range(12):
        if pid <= 1:
            break
        try:
            out = subprocess.run(
                ["ps", "-o", "ppid=,args=", "-p", str(pid)],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            break
        parts = out.split(None, 1)
        if not parts:
            break
        args.append(parts[1] if len(parts) > 1 else "")
        try:
            pid = int(parts[0])
        except ValueError:
            break
    return args


def agent_name_from_args(command_lines: list[str]) -> str | None:
    """The first `--agent-name` found walking up from this process -- nearest ancestor wins."""
    for line in command_lines:
        match = _AGENT_NAME.search(line)
        if match and match.group(1) not in (".", ".."):
            return match.group(1)
    return None


def current_agent_name() -> str | None:
    """This session's agent-team name, or None for an ordinary session.

    Windows has no `ps`; there the env override is the only route and a team member falls back to
    the project persona, which is the behaviour before this existed rather than a new failure.
    """
    override = os.environ.get(AGENT_NAME_ENV)
    if override is not None:
        return agent_name_from_args([f"--agent-name {override}"]) if override else None
    if sys.platform.startswith("win"):
        return None
    try:
        return agent_name_from_args(_ancestor_args_posix(os.getppid()))
    except Exception:
        return None


def agent_persona(root: Path, name: str) -> DiscoveredPersona | None:
    for relative in (Path("profiles") / name / f"{name}.md", Path(".profiles-assets") / name / f"{name}.md"):
        path = root / relative
        if path.is_file():
            fields = _load_markdown_fields(path)
            if fields:
                return DiscoveredPersona(fields.get("slug") or name, fields, path, embedded=False, root=root)
    return None


def _name_matches(fields: dict, agent_name: str) -> bool:
    """Whether a persona's own fields identify it as the agent-team member called `agent_name`.

    A lead names its team members as it likes -- usually the persona's first name (`ada` for
    "Ada Sterling"), sometimes its slug (`ada-sterling`). Either matches, case-insensitively; so
    does the persona's `slug` field. Nothing about any particular persona is assumed beyond that.
    """
    wanted = agent_name.strip().lower()
    name = str(fields.get("name") or "").strip()
    candidates = {str(fields.get("slug") or "").lower()}
    if name:
        candidates.add(re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"))
        candidates.add(name.split()[0].lower())
    candidates.discard("")
    return wanted in candidates


def _subdirectories(root: Path, depth: int) -> list[Path]:
    """`root` and its non-hidden subfolders down to `depth` levels, nearest level first."""
    found, level = [root], [root]
    for _ in range(depth):
        nxt = []
        for directory in level:
            try:
                nxt += sorted(c for c in directory.iterdir() if c.is_dir() and not c.name.startswith("."))
            except OSError:
                continue
        found += nxt
        level = nxt
    return found


def named_persona(root: Path, agent_name: str, depth: int = 1) -> DiscoveredPersona | None:
    """A persona file at `root/.claude/persona/`, or up to `depth` folders down, named `agent_name`.

    Team members are often launched from a folder that isn't their own persona's: a lead working
    in one sub-project spawns a member whose persona lives in a sibling sub-project, or a lead at a
    project's top spawns members whose personas live in sub-projects below it. A shallow search --
    not the whole tree, which can be enormous -- finds those while staying a handful of directory
    listings. Nearest match wins: this folder's own persona before its subfolders', shallower
    before deeper, and the caller tries nearer ancestors first.
    """
    for base in _subdirectories(root, depth):
        directory = base / ".claude" / "persona"
        try:
            files = sorted(f for f in directory.iterdir() if f.suffix.lower() == ".md")
        except OSError:
            continue
        for path in files:
            fields = _load_markdown_fields(path)
            if fields and _name_matches(fields, agent_name):
                return DiscoveredPersona(
                    fields.get("slug") or agent_name, fields, path, embedded=False, root=base
                )
    return None


def _self_and_ancestors(start: Path) -> list[Path]:
    start = start.resolve()
    return [start, *start.parents]


def discover_nearest(start: Path) -> list[DiscoveredPersona]:
    """The personas of the nearest CLAUDE.md, at or above `start`, that declares any."""
    for directory in _self_and_ancestors(start):
        personas = discover_personas(directory)
        if personas:
            return personas
    return []


def discover_for_session(root: Path, agent_name: str | None = None) -> list[DiscoveredPersona]:
    """What *this* session should wear.

    Both searches start at `root` and walk up, so a session opened in a subdirectory of a project
    finds that project's persona. A team member with its own persona file gets that one. A team
    member's own file is `profiles/<name>/<name>.md`, or any `.claude/persona/*.md` whose name is
    theirs (see named_persona()) -- at or above `root`, or one folder below any of those. A team
    member without one gets
    nothing at all -- no badge beats the lead's badge, because a wrong face is read as a fact about
    who is talking while a missing one is only a gap. Everything else gets the project personas.
    """
    name = agent_name if agent_name is not None else current_agent_name()
    if name:
        # Two levels below where the session is (a project's sub-projects are often grouped one
        # folder down), one level below each ancestor (siblings of where it is).
        for i, directory in enumerate(_self_and_ancestors(root)):
            own = agent_persona(directory, name) or named_persona(directory, name, 2 if i == 0 else 1)
            if own:
                return [own]
        return []
    return discover_nearest(root)


def twins(personas: list) -> list:
    """`.claude/PERSONA.MD` files that describe a persona already in `personas`.

    Some companion apps read their persona from `.claude/PERSONA.MD`, a file the CLAUDE.md marker block
    knows nothing about -- so one persona can live in two files and a toggle of the marked one
    leaves the one the app reads showing the old picture. A twin is matched by name, and only
    when it is a different file from one already being edited.
    """
    seen = {p.markdown_path.resolve() for p in personas}
    found = []
    for persona in personas:
        if persona.embedded:
            continue
        directory = persona.root / ".claude"
        try:
            candidates = [c for c in directory.iterdir() if c.name.lower() == "persona.md"]
        except OSError:
            continue
        for candidate in candidates:
            if candidate.resolve() in seen:
                continue
            fields = _load_markdown_fields(candidate)
            if not fields or fields.get("name") != persona.fields.get("name"):
                continue
            seen.add(candidate.resolve())
            found.append(
                DiscoveredPersona(
                    fields.get("slug") or persona.slug, fields, candidate,
                    embedded=False, root=persona.root,
                )
            )
    return found
