# Costumes

A costume is the same persona (same person, face and seed) in a different outfit. Every persona has the implicit costume `default`, its base outfit. Extra costumes each have a SFW picture, an NSFW picture, or both, so costume and variant are independent: `/display-profile costume pirate` picks the outfit, `/display-profile nsfw on|off` picks which of that outfit's pictures is shown.

## Where costumes live

The profile's top-level `costumes:` key points (root-relative) at a JSON manifest, `<asset_dir>/costumes/costumes.json` by default, beside the costume pictures. It is a sidecar rather than frontmatter because the profile parser only reads one level of nesting. Schema: `assets/costumes.schema.json`.

```json
{
  "schema_version": 1,
  "base": {"image_sfw": ".claude/persona/persona.gif", "still_sfw": ".claude/persona/persona.png", "image_nsfw": null, "still_nsfw": null},
  "costumes": {
    "fireworks": {
      "description": "vintage denim jacket covered in enamel pins, sparkly mouse-ear headband",
      "image_sfw": ".claude/persona/costumes/fireworks.gif",
      "still_sfw": ".claude/persona/costumes/fireworks.png",
      "image_nsfw": null, "still_nsfw": null,
      "prompt": "...", "seed": 13108, "method": "edit", "created_at": "2026-12-11T00:00:00Z"
    }
  }
}
```

`base` is a snapshot of the base outfit taken when the manifest is created. It keeps `default` findable after `image:` has moved onto a costume, which matters for profiles written before `image_sfw` existed. `still_*` is the PNG each picture was made from (a GIF's source frame); it is what later edits and GIFs start from.

The profile's `display:` block gains `costume: <name>` (absent or `default` means the base outfit) and `costume_shuffle: true|false`. `image:` and the body picture link always point at the selected costume and variant, so readers that know nothing of costumes still show the right picture.

## Rules

- **The variant never changes implicitly.** Switching to a costume with no picture for the active variant is refused with a message naming the costumes that have one. `random` only picks costumes that have the active variant. An NSFW picture is never shown unasked.
- Names are slugs. `default`, `random`, `off`, `none` and `list` are reserved.
- Costume pictures follow the persona's asset policy: they sit under the persona's asset folder, so a gitignored persona's costumes are gitignored too.

## Generating a costume (`/profile-gen --costume "<outfit>"`)

Use this flow when `/profile-gen` is given `--costume`. It adds an outfit to an **existing** persona; it does not create a persona. Flags: `--costume "<outfit description>"`, optional `--costume-name NAME` (otherwise derive a short slug from the description and confirm it), and one of `--sfw-only` (default), `--nsfw-only`, `--both`.

1. **Plan.** `python3 scripts/add_costume.py --root <PROJECT_ROOT> [--slug SLUG] --plan` prints `slug`, `manifest_path`, `asset_dir`, `reference_sfw`, `reference_nsfw`, `reference` (whichever still exists, SFW preferred; it's the same face), `seed`, `backend`, `gif_mode`, `base_prompt` (the original subject prompt with the NSFW and motion clauses stripped) and `existing` costume names. Refuse a name already in `existing` unless the user wants it replaced (`--replace` in step 4).

2. **Backend.** Use the persona's own `backend` unless the user says otherwise, and run `check_config.py` as in SKILL.md step 4. Face consistency comes from an **image-edit** backend that restyles the reference still:
   - `comfyui`: needs an edit workflow, `COMFYUI_EDIT_WORKFLOW` or `--edit-workflow`. If the server has ReActor (`ReActorFaceSwap` in `/object_info`), start from `assets/comfyui-workflow-kontext-edit-facelock.json`: Flux Kontext dev changes the outfit, then ReActor swaps the source still's face back in. Kontext alone gets close but measurably drifts the face (on the first live test: a rounder jaw and darker hair). Without ReActor, use `assets/comfyui-workflow-kontext-edit.json`. Confirm its model, text-encoder and VAE filenames against `inspect_comfyui.py` / `/object_info` and adjust the copy before use. Save the adjusted copy as `<asset_dir>/comfyui-workflow-edit.json`. **For NSFW pictures, Kontext won't work:** stock Kontext dev re-clothes the subject on every NSFW edit, and no uncensored Kontext finetune or Kontext-trained NSFW LoRA exists. Use `assets/comfyui-workflow-klein-edit-nsfw-facelock.json` instead (Flux.2 Klein 9B, an NSFW-capable finetune plus an edit-trained LoRA, then the same ReActor face lock) as the `--edit-workflow` for the `--nsfw` run. Smoke-test it by running the generation: schema checks alone prove nothing.
   - `chatgpt`, `grok`: edit natively (`/v1/images/edits`).
   - `grok-cli`, or ComfyUI with no edit workflow: no edit support. `generate_image.py` falls back to a fresh generation from the base prompt plus the outfit at the base seed and reports `face_may_drift: true`. Tell the user the face may not match.

3. **Generate** each requested variant into `<asset_dir>`:

   ```
   python3 scripts/generate_image.py --backend <backend> --prompt-file <file holding base_prompt> \
     --costume "<outfit>" --reference-image <reference> --seed <seed> \
     --out <asset_dir>/<name>.png [--edit-workflow <asset_dir>/comfyui-workflow-edit.json] [--workflow <base workflow>]
   ```

   For the NSFW picture add `--nsfw` and write `<asset_dir>/<name>-nsfw.png`. Use the costume's new SFW still as the reference if one was just made (it already wears the outfit), otherwise `reference`. Make the outfit description say what is revealed ("her jacket, now worn wide open with nothing underneath", "her sundress pulled down to her waist") and name the accessories to keep. With the Klein template and the costume's SFW still as reference, the NSFW picture keeps the pose, room and every accessory. Check the NSFW result visually exactly as SKILL.md step 7b says. If the edit model re-clothes her (stock Kontext does), switch to the Klein template; with no NSFW-capable edit model at all, re-run without `--reference-image` (the seed fallback, on the persona's base checkpoint workflow) and record `--method seed`, accepting that the outfit details and pose drift.

   Describe **only the outfit** in `--costume` (accessories included). Asking for a new backdrop as well makes the edit model recompose the whole shot (new pose, new framing), which costs face consistency.

   Look at every result before moving on. If the face is clearly a different person, re-roll with another seed before recording it.

4. **GIF.** If `gif_mode` is `native`, animate each still with `make_gif.py --png <still> --out <asset_dir>/<name>[-nsfw].gif`, passing the same prompt and `--nsfw` for the NSFW one, exactly like SKILL.md step 8. The GIF is the costume's `image_*` and the PNG its `still_*`. Never substitute a synthetic pan/zoom for a persona whose base is natively animated.

5. **Record.**

   ```
   python3 scripts/add_costume.py --root <PROJECT_ROOT> [--slug SLUG] --name <name> \
     --description "<outfit>" [--image-sfw <path> --still-sfw <png>] [--image-nsfw <path> --still-nsfw <png>] \
     --prompt "<outfit>" --seed <seed> --method edit|seed [--replace]
   ```

   Paths are root-relative. This creates the manifest on first use and adds `costumes:` to the profile (and to a `.claude/PERSONA.MD` twin). It does not switch the persona into the costume.

6. **Offer to switch:** `/display-profile costume <name>`. If only an NSFW picture was made, remind the user it shows only after `/display-profile nsfw on`.

## Switching (`/display-profile`)

`toggle_display.py --costume <query>` accepts an exact name, `default`/`off`, `random`, or any natural-language description ("the one with the mouse ears"), matched against names and descriptions. A unique match is applied. An ambiguous or empty match exits nonzero with `{"error", "match", "candidates": [{name, description, variants}]}`; pick the candidate whose description best fits what the user meant and re-run with its exact name. If none fits, say so and offer `/profile-gen --costume`. `--list-costumes` prints the catalog and changes nothing. `--costume-shuffle on` makes the SessionStart hook (`show_profile.py --autostart-only`) put on a random costume each session; an explicit `/display-profile` never shuffles.
