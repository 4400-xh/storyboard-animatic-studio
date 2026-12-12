---
name: storyboard-animatic-studio
description: Turn ordered storyboard images into a timed local animatic preview, hot-swap alternate music at the same playhead, and export one or all music versions. Use for storyboard animatics, shot-list video previews, or comparing music options against a fixed edit.
metadata:
  short-description: Preview storyboard cuts and compare music
---

# Storyboard Animatic Studio

Build a reviewable animatic from ordered stills without turning it into a finished live-action edit. Keep the storyboard's drawing style, shot timing and explicit camera direction intact; use the studio to test whether the cut reads before committing to production.

The bundled tool has a local browser review room and an FFmpeg exporter. The browser player keeps the current playhead when switching music. Exports preserve the same shot timestamps so different music candidates can be compared fairly.

## Workflow

1. Inspect the supplied storyboard images, shot script and any existing timing plan.
2. Create or update `animatic.json`. Read [references/manifest.md](references/manifest.md) for the full schema only when creating a new project or changing fields.
3. Assign a duration to every shot from its information load, action, reaction, dialogue and intended pause. Do not fill a uniform cadence. Keep short cuts, normal holds and deliberate long holds when the material needs them.
4. Use `camera: "none"` by default. Enable a camera preset only when the shot script or board explicitly calls for a push, pull, pan, tilt, handheld move or drift. Preserve the requested direction; otherwise use a hard cut.
5. Put fixed dialogue, voiceover and sound effects in `audio_layers`. Put candidates only in `music`. Music switching must not alter the fixed shot timeline or shift spoken-word sync.
6. Validate before review:

   ```bash
   python3 <skill>/scripts/storyboard_studio.py validate <project>
   ```

7. Start the local review room:

   ```bash
   python3 <skill>/scripts/storyboard_studio.py serve <project> --port 8787
   ```

   Add `--open` only when the environment allows opening a browser. If operating this Mac through computer use, ask the user before opening or observing the browser.

8. In the studio, compare the music candidates while preserving the current shot and timecode. The **BGM source timeline** below the main scrubber shows a full-track waveform. For tracks longer than the cut, drag the highlighted segment across that waveform to choose the source-audio in-point. Confirm volume, excerpt and pacing before exporting.
9. Render a draft while iterating, then choose one candidate or export all:

   ```bash
   python3 <skill>/scripts/storyboard_studio.py render <project> --draft --music all
   python3 <skill>/scripts/storyboard_studio.py render <project> --music music-a
   ```

10. To share the review room with a director or other reviewer, create a read-only static bundle:

    ```bash
    python3 <skill>/scripts/storyboard_studio.py bundle <project> --force
    ```

    Send the generated `animatic-share.zip`, or upload the `animatic-share` folder to any static host. The reviewer can open `index.html` directly; no Python, FFmpeg or account is required. Music switching remains available, while editing and local export controls are hidden.

11. Verify each output with `ffprobe`, inspect the report, and confirm the exported duration matches the intended animatic length.

## Required checks

- Every shot has a positive duration and an existing image.
- The pacing report does not report nearly uniform timing. If it does, revise the edit before delivery; use `--allow-uniform` only when the user explicitly wants a deliberately metronomic piece.
- A camera move is traceable to an explicit cue in the source board or script. Do not invent camera moves merely to animate every shot.
- Alternate music starts at the same playhead during preview and never changes shot boundaries.
- A long source track uses `in_point_seconds`; the exported cut begins at that source time and remains locked to the same shot timeline.
- Waveform peaks are generated once by FFmpeg and cached; static share bundles embed them, so reviewers can see the waveform without a server.
- Dialogue and voiceover remain on their own fixed audio layers. Do not time-stretch footage to make it fit newly selected music.
- Name each camera source in `source` or `notes` when that helps later review.

## Inputs and outputs

- Input: one project folder containing `animatic.json`, storyboard images, optional music files and optional fixed audio layers.
- Review: local browser page on `127.0.0.1`; no upload or cloud account is required.
- Share: self-contained static folder/ZIP generated with `bundle`; suitable for direct handoff or static hosting.
- Output: one H.264/AAC MP4 per selected music candidate, plus `render-report.json` containing shot frame counts, pacing data and warnings.

Use `init` only to scaffold a project from an image folder. Its default durations are intentionally conservative placeholders; replace them with shot-specific timings before review or export.

```bash
python3 <skill>/scripts/storyboard_studio.py init ./new-animatic --images ./boards --music ./music
```
