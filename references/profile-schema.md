# Profile schema reference

Canonical definition: `assets/profile.schema.json`. This document explains each field in
plain language and shows one example of each render mode.

## Fields

| Field | Required | Type | Notes |
|---|---|---|---|
| `schema_version` | yes | `1` (const) | Bump only if the schema shape changes. |
| `name` | yes | string | Human-readable display name, e.g. `"Ada Sterling"`. |
| `slug` | yes | string | `^[a-z0-9]+(-[a-z0-9]+)*$` — derived from `name` via `storage.slugify()`. Used in file/dir names and as the CLAUDE.md marker-block key. |
| `image` | yes | string (path) | Path to the persona's **currently selected** picture, relative to the repo root — a static PNG, or an animated GIF if one was generated (see `generation.gif_mode`). One file, not both; a GIF replaces the PNG here rather than sitting alongside it. The markdown body's visible `![name](...)` points at the same file, but its link is written relative to the profile's own markdown file rather than the repo root (a markdown renderer resolves image links against the file's directory, so `.claude/persona/persona.md` links `persona.gif`, not `.claude/persona/persona.gif`). For a SFW-only persona this is simply its picture; for one with both variants it is a copy of `image_sfw` or `image_nsfw`, whichever `display.variant` selects, and `/display-profile nsfw ...` rewrites it (and the body link) on every switch — so any program reading the profile generically, knowing nothing of variants, shows the selected picture. |
| `image_sfw` | no | string (path) or `null` | Path to the persona's **SFW** picture. Written only for a persona that also has `image_nsfw`, so `image` can move between the two without losing either. A two-variant profile written before this key existed gets it added by its first variant switch. |
| `image_nsfw` | no | string (path) or `null` | Path to the persona's optional **NSFW** picture — the same character from the same seed and base prompt, generated a second time with the NSFW clause added. While `display.variant` is `sfw` it appears in the frontmatter only. Switching to `nsfw` makes it `image` and the body's visible picture too — including inside a tracked CLAUDE.md for a `claude-md` (fully embedded) persona, so keep NSFW personas on `claude-md-ref` + gitignored. |
| `costumes` | no | string (path) or `null` | Path, relative to the repo root, to this persona's costume manifest (`assets/costumes.schema.json`). Added by `scripts/add_costume.py` with the first costume. See `references/costumes.md`. |
| `voice` | no | string or `null` | Opaque voice-name reference (e.g. a Kokoro TTS voice like `af_jessica`). Metadata only — no audio is synthesized. See `references/voices.md`. |
| `personality` | no | string or `null` | Free-form prose description of the persona's personality/register. |
| `nsfw` | yes | boolean | **Derived, not supplied**: true exactly when `image_nsfw` is set, i.e. "this persona has an NSFW variant available to switch to". `write_profile.py` computes it and rejects a fields file that passes `nsfw: true` without an `image_nsfw`. |
| `display` | yes | object | Whether `scripts/show_profile.py` shows this persona's picture/name inline in the terminal. See below. |
| `generation` | yes | object | Provenance of how the image was produced. See below. |

### `display` object

| Field | Required | Type | Notes |
|---|---|---|---|
| `image` | yes | boolean | Show the profile picture inline in a supporting terminal (iTerm2/WezTerm, Kitty, or sixel via `img2sixel`) when `show_profile.py` runs. Set at generation time via `--show-image`/`--no-image`; `true` by default. |
| `name` | yes | boolean | Print the persona's name when `show_profile.py` runs. Set via `--show-name`/`--no-name`; `true` by default. |
| `autostart` | yes | boolean | Whether a `SessionStart` hook shows this persona *on its own*. Separate from `image`/`name`, which say what gets drawn once it is shown — `autostart: false` keeps a persona fully available via `/display-profile` while stopping it appearing unprompted. Only consulted under `show_profile.py --autostart-only` (what the hook passes); `true` by default. |
| `follow_cwd` | no | boolean | Whether this persona's session swaps its badge when it `cd`s into a folder that belongs to a *different* persona (the `CwdChanged` hook, `scripts/cwd_changed.py`). Read from the persona of the session's own project; `false` keeps that badge on screen wherever the session goes, for a project whose agent only visits other personas' folders rather than becoming them. Absent means `true`. Set with `toggle_display.py --follow-cwd on\|off`. |
| `costume` | no | string (slug) | Which costume is worn. Absent or `default` means the base outfit; an unknown name falls back to it. Set by `/display-profile costume ...` (`toggle_display.py --costume`), which also points `image:` and the body link at that costume's picture. `show_profile.py --costume` overrides it for one invocation. |
| `costume_shuffle` | no | boolean | When `true`, the SessionStart hook (`show_profile.py --autostart-only`) puts on a random costume that has the current variant, and stores it. Absent means `false`. |
| `variant` | yes | `"sfw"` \| `"nsfw"` | *Which* of the persona's two pictures is currently on screen. `"sfw"` by default, and forced to `"sfw"` at write time for a persona with no `image_nsfw`. Flipped by `/display-profile nsfw on\|off\|toggle` (`toggle_display.py --variant`), which rewrites this line plus `image:` and the body's picture link to match (adding `image_sfw` the first time, for an older profile), and nothing else. `show_profile.py --variant` overrides it for one invocation without changing it. |

Written by every profile-gen run from this point forward. A profile written before this field
existed simply lacks it — `show_profile.py` treats a missing `display` (or a missing `image`/
`name` key within it) as `true`, so older profiles keep behaving as if both were on, and a
missing `variant` as `"sfw"`. `toggle_display.py` appends a key the block doesn't have yet
rather than erroring. See `references/terminal-display.md` for how `show_profile.py` uses this.

### Profiles written before variants existed

Such a profile has one `image` and no `image_nsfw`, and its `nsfw` flag meant "this one picture
is explicit". `profilegen/variants.py` reinterprets that shape rather than breaking it: when
`nsfw: true` and there is no `image_nsfw`, the single picture is treated as the **NSFW** variant
and the persona has no SFW one. It therefore still displays exactly as it always did, and asking
for the SFW variant reports that there isn't one instead of quietly showing the explicit picture.
A legacy `nsfw: false` profile is an ordinary SFW-only persona, unchanged.

### `generation` object

| Field | Required | Type | Notes |
|---|---|---|---|
| `backend` | yes | `"chatgpt"` \| `"grok"` \| `"grok-cli"` \| `"comfyui"` \| `"mock"` | Which backend produced the image. |
| `model` | yes | string | Backend-reported model identifier (e.g. `gpt-image-1`, `grok-2-image`). |
| `prompt` | yes | string | Final positive prompt sent to the backend for the **SFW** picture. The NSFW variant is the same prompt plus the NSFW clause `prompt.py` appends, so it isn't recorded separately. |
| `negative_prompt` | no | string or `null` | Final negative prompt, if the backend supports one (ComfyUI). `null` for backends without a negative-prompt concept. |
| `seed` | yes | integer or `null` | Seed used for the generation, when known. |
| `gif_mode` | yes | `"native"` \| `"synthetic"` \| `null` | Whether `image` is an animated GIF and how it was produced, or `null` when `image` is a plain static PNG. |
| `created_at` | yes | string (ISO 8601 date-time) | When the profile was generated. |

`generation` describes both variants: they come from one backend, one model, one seed and one
base prompt, which is exactly what makes them the same person.

A GIF-based profile looks identical except `image` ends in `.gif` and `gif_mode` is
`"native"`/`"synthetic"` instead of `null` — e.g. `image: "profiles/ada-sterling/ada-sterling.gif"`,
`gif_mode: "synthetic"`. There's never a separate animated-image field to also populate.

## Example: standalone file

Rendered by `templates/profile.standalone.md.j2` via `render.render_standalone()`. See
`assets/example-profile/example-profile.md` for a full committed sample.

```markdown
---
schema_version: 1
name: "Ada Sterling"
slug: "ada-sterling"
image: "assets/example-profile/example-profile.png"
voice: "af_jessica"
nsfw: false
display:
  image: true
  name: true
  autostart: true
  variant: sfw
generation:
  backend: "mock"
  model: "mock-v1"
  prompt: "portrait of a calm, precise engineer"
  negative_prompt: blurry, low quality
  seed: 42
  gif_mode: null
  created_at: "2026-09-10T00:00:00Z"
---

# Ada Sterling

![Ada Sterling](example-profile.png)

## Personality

Warm, precise, and a little wry.
```

## Example: `claude-md-ref` (recommended for private/NSFW personas)

**Tracked (`--assets tracked`)**: the persona's markdown is stored exactly like the
standalone-file example above (co-located with its assets, slug-named, visible in the repo), and
`storage.write_claude_md_reference()` keeps a one-line import in `CLAUDE.md`:

```markdown
<!-- profile-gen:start slug=ada-sterling -->
@profiles/ada-sterling/ada-sterling.md
<!-- profile-gen:end slug=ada-sterling -->
```

**Gitignored (`--assets gitignored`)** — the private/NSFW case: the persona lives at a **fixed,
generic path** instead, `.claude/persona/persona.md`, never derived from its name, so the tracked
reference can't reveal identity either:

```markdown
<!-- profile-gen:start slug=persona -->
@.claude/persona/persona.md
<!-- profile-gen:end slug=persona -->
```

`@<path>` is Claude Code's own file-import syntax — anyone opening the project gets the persona
loaded automatically, without any of its content (name, personality, prompts, NSFW flag) ever
being inlined into a tracked file, and in the gitignored case not even its *name* appears in the
tracked reference. Re-running with the same slug/fixed-key replaces this reference block in
place. This mirrors a common hand-rolled pattern (e.g. a project's `CLAUDE.md` importing a fixed
`@.claude/PERSONA.md`) but scopes `.gitignore` narrowly to `.claude/persona/` instead of
blanket-ignoring all of `.claude/`. The trade-off of the fixed path: only one gitignored persona
is addressable this way per project at a time.

## Example: fully embedded in CLAUDE.md (`--output claude-md`)

Rendered by `templates/profile.embedded.md.j2` via `render.render_embedded()` and inserted/
replaced in place by `storage.write_markdown_output(..., output="claude-md", ...)`. Use this only
when the persona itself is meant to be shared/committed as-is — its full content lands in a
tracked file regardless of the `--assets` choice.

```markdown
<!-- profile-gen:start slug=ada-sterling -->
### Ada Sterling

![Ada Sterling](assets/example-profile/example-profile.png)

\`\`\`yaml
schema_version: 1
name: "Ada Sterling"
slug: "ada-sterling"
image: "assets/example-profile/example-profile.png"
voice: "af_jessica"
nsfw: false
display:
  image: true
  name: true
  autostart: true
  variant: sfw
generation:
  backend: "mock"
  model: "mock-v1"
  prompt: "portrait of a calm, precise engineer"
  negative_prompt: blurry, low quality
  seed: 42
  gif_mode: null
  created_at: "2026-09-10T00:00:00Z"
\`\`\`

**Personality:** Warm, precise, and a little wry.
<!-- profile-gen:end slug=ada-sterling -->
```

Re-running profile-gen with the same `slug` replaces this block in place rather than
duplicating it — see `storage.write_markdown_output()`.
