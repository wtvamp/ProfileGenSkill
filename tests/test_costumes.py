"""Costumes: the catalog, natural-language matching, random picks, and the CLIs that use them."""
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from profilegen import costumes, frontmatter  # noqa: E402

_TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d494844520000000100000001080600000"
    "01f15c4890000000a49444154789c6360000002000100"
    "56d0dd8f0000000049454e44ae426082"
)


def _run(args, env=None):
    return subprocess.run(
        [sys.executable, *args], capture_output=True, text=True, cwd=str(REPO_ROOT), env=env
    )


def _ok(result):
    assert result.returncode == 0, result.stdout + result.stderr
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    return [json.loads(line) for line in lines]


def _persona(tmp_path, with_nsfw=False, output="claude-md-ref", slug="vera-lux"):
    fields = {
        "schema_version": 1,
        "name": "Vera Lux",
        "slug": slug,
        "image": f"{slug}.png",
        "generation": {
            "backend": "mock", "model": "mock-v1", "prompt": "portrait of Vera, nude, topless, "
            "bare breasts, bare skin, sensual pose, intimate boudoir setting",
            "negative_prompt": None, "seed": 7, "gif_mode": None,
            "created_at": "2026-01-01T00:00:00Z",
        },
    }
    if with_nsfw:
        fields["image_nsfw"] = f"{slug}-nsfw.png"
    fields_file = tmp_path / "fields.json"
    fields_file.write_text(json.dumps(fields), encoding="utf-8")
    [written] = _ok(_run([
        "scripts/write_profile.py", "--fields-file", str(fields_file), "--root", str(tmp_path),
        "--output", output, "--assets", "tracked",
    ]))
    (tmp_path / written["image_path"]).write_bytes(_TINY_PNG)
    if written.get("image_nsfw_path"):
        (tmp_path / written["image_nsfw_path"]).write_bytes(_TINY_PNG)
    return written


def _add(tmp_path, name, description, sfw=True, nsfw=False, extra=()):
    folder = tmp_path / "costume-src"
    folder.mkdir(exist_ok=True)
    args = ["scripts/add_costume.py", "--root", str(tmp_path), "--name", name,
            "--description", description, "--method", "edit", *extra]
    if sfw:
        (folder / f"{name}.png").write_bytes(_TINY_PNG)
        args += ["--image-sfw", f"costume-src/{name}.png"]
    if nsfw:
        (folder / f"{name}-nsfw.png").write_bytes(_TINY_PNG)
        args += ["--image-nsfw", f"costume-src/{name}-nsfw.png"]
    return _run(args)


def _toggle(tmp_path, *extra):
    return _run(["scripts/toggle_display.py", "--root", str(tmp_path), *extra])


def _fields(markdown_path):
    return frontmatter.extract_frontmatter(Path(markdown_path).read_text(encoding="utf-8"))


# --- pure catalog / matching ----------------------------------------------------------------

def _cat():
    return {
        "default": costumes.Costume("default", "the base outfit", sfw="a.png", nsfw="a-n.png"),
        "pirate": costumes.Costume("pirate", "weathered pirate captain coat, tricorn hat", sfw="p.png"),
        "fireworks": costumes.Costume(
            "fireworks", "denim jacket covered in enamel pins, mouse-ear headband", sfw="f.png"
        ),
        "boudoir": costumes.Costume("boudoir", "silk robe", nsfw="b-n.png"),
        "space-pirate": costumes.Costume("space-pirate", "chrome spacesuit, eyepatch", sfw="s.png"),
    }


def test_catalog_without_a_manifest_is_just_the_base_outfit(tmp_path):
    cat = costumes.catalog({"image": "x.png"}, tmp_path)
    assert list(cat) == ["default"]
    assert cat["default"].sfw == "x.png"


def test_a_broken_manifest_degrades_to_the_base_outfit(tmp_path):
    (tmp_path / "c.json").write_text("{not json", encoding="utf-8")
    cat = costumes.catalog({"image": "x.png", "costumes": "c.json"}, tmp_path)
    assert list(cat) == ["default"]


def test_manifest_base_snapshot_wins_over_a_moved_image_key(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps({
        "base": {"image_sfw": "base.png"},
        "costumes": {"pirate": {"image_sfw": "p.png"}},
    }), encoding="utf-8")
    # image: now points at the pirate picture, as it does once that costume is selected
    cat = costumes.catalog({"image": "p.png", "costumes": "c.json"}, tmp_path)
    assert cat["default"].sfw == "base.png"
    assert cat["pirate"].sfw == "p.png"


@pytest.mark.parametrize("query,expected", [
    ("pirate", "pirate"),
    ("Pirate", "pirate"),
    ("mouse ears", "fireworks"),
    ("the one with the enamel pins", "fireworks"),
    ("tricorn", "pirate"),
    ("spacesuit", "space-pirate"),
    ("firework", "fireworks"),
])
def test_match_finds_the_costume_a_description_means(query, expected):
    assert costumes.match(query, _cat(), "sfw").name == expected


def test_match_reports_ambiguity_with_candidates_instead_of_guessing():
    found = costumes.match("captain", {**_cat(), "navy": costumes.Costume("navy", "navy captain uniform", sfw="n.png")}, "sfw")
    assert found.kind == "ambiguous"
    assert {"pirate", "navy"} <= set(found.candidates)


def test_match_with_nothing_in_common_lists_every_costume():
    found = costumes.match("wedding dress", _cat(), "sfw")
    assert found.kind == "none"
    assert set(found.candidates) == set(_cat())


def test_a_tie_goes_to_the_only_costume_with_the_active_variant():
    cat = {
        "default": costumes.Costume("default", "", sfw="a.png"),
        "robe-day": costumes.Costume("robe-day", "silk robe", sfw="r.png"),
        "robe-night": costumes.Costume("robe-night", "silk robe", nsfw="rn.png"),
    }
    assert costumes.match("robe", cat, "nsfw").name == "robe-night"


def test_random_never_picks_a_costume_without_the_active_variant():
    rng = random.Random(0)
    picks = {costumes.pick_random(_cat(), "sfw", "default", rng) for _ in range(200)}
    assert "boudoir" not in picks and "default" not in picks
    assert picks == {"pirate", "fireworks", "space-pirate"}


def test_random_returns_the_current_costume_when_it_is_the_only_choice():
    cat = {"default": costumes.Costume("default", "", sfw="a.png")}
    assert costumes.pick_random(cat, "sfw", "default") == "default"
    assert costumes.pick_random(cat, "nsfw", "default") is None


def test_resolve_falls_back_to_the_base_outfit_for_an_unknown_costume(tmp_path):
    res = costumes.resolve({"image": "x.png", "display": {"costume": "gone"}}, tmp_path)
    assert res.costume == "default" and res.costume_fell_back and res.path == "x.png"


# --- add_costume.py -------------------------------------------------------------------------

def test_plan_reports_reference_seed_and_a_clean_base_prompt(tmp_path):
    _persona(tmp_path)
    [plan] = _ok(_run(["scripts/add_costume.py", "--root", str(tmp_path), "--plan"]))
    assert plan["seed"] == 7
    assert plan["reference_sfw"].endswith("vera-lux.png")
    assert "nude" not in plan["base_prompt"] and plan["base_prompt"].startswith("portrait of Vera")
    assert plan["manifest_path"].endswith("costumes/costumes.json")
    assert plan["existing"] == []


def test_add_creates_the_manifest_and_the_costumes_key_once(tmp_path):
    written = _persona(tmp_path)
    [first] = _ok(_add(tmp_path, "Pirate", "pirate captain coat"))
    assert first["costume"] == "pirate" and first["costumes_key_added"] is True
    [second] = _ok(_add(tmp_path, "fireworks", "denim jacket, mouse ears"))
    assert second["costumes_key_added"] is False

    text = Path(written["markdown_path"]).read_text(encoding="utf-8")
    assert text.count("costumes:") == 1
    manifest = json.loads((tmp_path / first["manifest_path"]).read_text())
    assert set(manifest["costumes"]) == {"pirate", "fireworks"}
    assert manifest["base"]["image_sfw"].endswith("vera-lux.png")


def test_add_refuses_reserved_names_and_duplicates(tmp_path):
    _persona(tmp_path)
    assert _add(tmp_path, "default", "x").returncode != 0
    assert _add(tmp_path, "random", "x").returncode != 0
    _ok(_add(tmp_path, "pirate", "coat"))
    dup = _add(tmp_path, "pirate", "other coat")
    assert dup.returncode != 0 and "--replace" in dup.stdout
    _ok(_add(tmp_path, "pirate", "other coat", extra=("--replace",)))


# --- toggle_display.py ----------------------------------------------------------------------

def test_switch_costume_by_description_moves_image_and_body_link(tmp_path):
    written = _persona(tmp_path)
    _ok(_add(tmp_path, "pirate", "weathered pirate captain coat, tricorn hat"))
    [result] = _ok(_toggle(tmp_path, "--costume", "the tricorn one"))
    assert result["display"]["costume"] == "pirate"

    fields = _fields(written["markdown_path"])
    assert fields["image"] == "costume-src/pirate.png"
    text = Path(written["markdown_path"]).read_text(encoding="utf-8")
    assert "pirate.png)" in text

    [back] = _ok(_toggle(tmp_path, "--costume", "default"))
    assert back["display"]["costume"] == "default"
    assert _fields(written["markdown_path"])["image"].endswith("vera-lux.png")


def test_ambiguous_costume_query_lists_candidates_and_changes_nothing(tmp_path):
    written = _persona(tmp_path)
    _ok(_add(tmp_path, "pirate", "pirate captain coat"))
    _ok(_add(tmp_path, "navy", "navy captain uniform"))
    before = Path(written["markdown_path"]).read_text(encoding="utf-8")
    result = _toggle(tmp_path, "--costume", "captain")
    assert result.returncode != 0
    report = json.loads(result.stdout)
    assert report["match"] == "ambiguous"
    assert {c["name"] for c in report["candidates"]} >= {"pirate", "navy"}
    assert Path(written["markdown_path"]).read_text(encoding="utf-8") == before


def test_switching_to_a_costume_without_the_active_variant_is_refused(tmp_path):
    _persona(tmp_path, with_nsfw=True)
    _ok(_add(tmp_path, "pirate", "pirate coat"))
    _ok(_toggle(tmp_path, "--variant", "nsfw"))
    refused = _toggle(tmp_path, "--costume", "pirate")
    assert refused.returncode != 0 and "no nsfw picture" in refused.stdout


def test_nsfw_toggle_applies_within_the_current_costume(tmp_path):
    written = _persona(tmp_path, with_nsfw=True)
    _ok(_add(tmp_path, "pirate", "pirate coat", nsfw=True))
    _ok(_toggle(tmp_path, "--costume", "pirate"))
    [result] = _ok(_toggle(tmp_path, "--variant", "nsfw"))
    assert result["display"] == {**result["display"], "costume": "pirate", "variant": "nsfw"}
    assert _fields(written["markdown_path"])["image"] == "costume-src/pirate-nsfw.png"

    _ok(_toggle(tmp_path, "--costume", "default"))
    assert _fields(written["markdown_path"])["image"].endswith("vera-lux-nsfw.png")


def test_nsfw_on_in_a_sfw_only_costume_names_the_costumes_that_have_one(tmp_path):
    _persona(tmp_path, with_nsfw=True)
    _ok(_add(tmp_path, "pirate", "pirate coat"))
    _ok(_toggle(tmp_path, "--costume", "pirate"))
    refused = _toggle(tmp_path, "--variant", "nsfw")
    assert refused.returncode != 0
    assert "default" in json.loads(refused.stdout)["error"]


def test_random_costume_and_list(tmp_path):
    _persona(tmp_path)
    _ok(_add(tmp_path, "pirate", "pirate coat"))
    [result] = _ok(_toggle(tmp_path, "--costume", "random"))
    assert result["display"]["costume"] == "pirate"  # the only choice that isn't current

    [listing] = _ok(_toggle(tmp_path, "--list-costumes"))
    assert listing["costume"] == "pirate"
    assert {c["name"]: c["selected"] for c in listing["costumes"]} == {"default": False, "pirate": True}


def test_costume_shuffle_flag_is_stored(tmp_path):
    written = _persona(tmp_path)
    [result] = _ok(_toggle(tmp_path, "--costume-shuffle", "on"))
    assert result["display"]["costume_shuffle"] is True
    assert "costume_shuffle: true" in Path(written["markdown_path"]).read_text(encoding="utf-8")


def test_costumes_work_for_a_persona_embedded_in_claude_md(tmp_path):
    _persona(tmp_path, output="claude-md")
    _ok(_add(tmp_path, "pirate", "pirate coat"))
    [result] = _ok(_toggle(tmp_path, "--costume", "pirate"))
    assert result["display"]["costume"] == "pirate"
    block = frontmatter.extract_embedded_block(
        (tmp_path / "CLAUDE.md").read_text(encoding="utf-8"), "vera-lux"
    )
    assert block["image"] == "costume-src/pirate.png"
    assert block["costumes"].endswith("costumes.json")


# --- show_profile.py ------------------------------------------------------------------------

@pytest.fixture
def state_env():
    env = dict(**os.environ)
    env["TERM_PROGRAM"] = "iTerm.app"
    for key in ("TMUX", "KITTY_WINDOW_ID"):
        env.pop(key, None)
    return env


def _show(tmp_path, env, *extra):
    result = _run(["scripts/show_profile.py", "--root", str(tmp_path), "--mode", "state", *extra], env=env)
    assert result.returncode == 0, result.stderr
    lines = [line for line in result.stdout.splitlines() if line.startswith("{")]
    return json.loads(lines[-1])


def test_show_reports_the_costume_and_honours_a_one_off_override(tmp_path, state_env):
    written = _persona(tmp_path)
    _ok(_add(tmp_path, "pirate", "pirate coat"))
    assert _show(tmp_path, state_env)["costume"] == "default"
    assert _show(tmp_path, state_env, "--costume", "pirate")["costume"] == "pirate"
    assert costumes.current(_fields(written["markdown_path"])) == "default"


def test_shuffle_only_happens_for_the_session_start_hook(tmp_path, state_env):
    written = _persona(tmp_path)
    _ok(_add(tmp_path, "pirate", "pirate coat"))
    _ok(_toggle(tmp_path, "--costume-shuffle", "on"))

    assert _show(tmp_path, state_env)["costume"] == "default"
    report = _show(tmp_path, state_env, "--autostart-only")
    assert report["costume"] == "pirate"
    fields = _fields(written["markdown_path"])
    assert fields["display"]["costume"] == "pirate"
    assert fields["image"] == "costume-src/pirate.png"


# --- generate_image.py ----------------------------------------------------------------------

def _prompt_file(tmp_path):
    path = tmp_path / "prompt.txt"
    path.write_text("portrait of Vera", encoding="utf-8")
    return str(path)


def test_costume_with_a_reference_image_uses_the_edit_path(tmp_path):
    pil = pytest.importorskip("PIL.Image")
    ref = tmp_path / "ref.gif"
    pil.new("RGB", (32, 32), (200, 100, 50)).save(ref, format="GIF")  # a GIF: first frame is used
    [out] = _ok(_run([
        "scripts/generate_image.py", "--backend", "mock", "--prompt-file", _prompt_file(tmp_path),
        "--out", str(tmp_path / "pirate.png"), "--width", "64", "--height", "64", "--seed", "7",
        "--costume", "pirate captain coat", "--reference-image", str(ref),
    ]))
    assert out["method"] == "edit" and out["model"] == "mock-edit-v1"
    assert "Keep exactly the same person" in out["positive_prompt"]
    assert "pirate captain coat" in out["positive_prompt"]
    assert "face_may_drift" not in out


def test_costume_without_edit_support_falls_back_to_the_seed(tmp_path, monkeypatch):
    from profilegen.backends import mock

    monkeypatch.setattr(mock.MockBackend, "supports_edit", False)
    sys.argv = [
        "generate_image.py", "--backend", "mock", "--prompt-file", _prompt_file(tmp_path),
        "--out", str(tmp_path / "pirate.png"), "--width", "64", "--height", "64", "--seed", "7",
        "--costume", "pirate captain coat", "--reference-image", str(tmp_path / "unused.png"),
    ]
    import importlib.util

    spec = importlib.util.spec_from_file_location("generate_image", REPO_ROOT / "scripts" / "generate_image.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        assert module.main() == 0
    out = json.loads(buf.getvalue())
    assert out["method"] == "seed" and out["face_may_drift"] is True and out["seed"] == 7
    assert out["positive_prompt"].startswith("portrait of Vera, wearing pirate captain coat")


@pytest.mark.parametrize(
    "template",
    [
        "comfyui-workflow-kontext-edit.json",
        "comfyui-workflow-kontext-edit-facelock.json",
        "comfyui-workflow-klein-edit-nsfw-facelock.json",
    ],
)
def test_edit_templates_resolve_every_injected_node(template):
    from profilegen.backends.base import PromptSpec
    from profilegen.backends.comfyui import inject

    workflow = json.loads((REPO_ROOT / "assets" / template).read_text())
    injected, resolved = inject(workflow, PromptSpec(positive="edit me", negative="x", seed=5), "src.png")
    assert injected[resolved["positive_node"]]["inputs"]["text"] == "edit me"
    assert injected[resolved["source_node"]]["inputs"]["image"] == "src.png"
    assert resolved["output_node"] and resolved["seed_nodes"] and resolved["latent_node"] is None
    if "kontext" in template:
        assert resolved["negative_node"]
    else:
        # Klein's negative is a ConditioningZeroOut with no text, and its latent size is linked
        # from GetImageSize: inject must leave both alone.
        assert resolved["negative_node"] is None
        assert injected[resolved["seed_nodes"][0]]["class_type"] == "RandomNoise"
        assert all(not isinstance(n["inputs"].get("width"), int) for n in injected.values())


def test_a_costume_with_only_the_other_variant_is_reachable_by_switching_both_at_once(tmp_path):
    written = _persona(tmp_path, with_nsfw=True)
    _ok(_add(tmp_path, "boudoir", "silk robe", sfw=False, nsfw=True))
    refused = _toggle(tmp_path, "--costume", "boudoir")
    assert refused.returncode != 0
    assert "costume boudoir nsfw on" in json.loads(refused.stdout)["error"]

    [both] = _ok(_toggle(tmp_path, "--costume", "boudoir", "--variant", "nsfw"))
    assert both["display"]["costume"] == "boudoir" and both["display"]["variant"] == "nsfw"
    assert _fields(written["markdown_path"])["image"] == "costume-src/boudoir-nsfw.png"
