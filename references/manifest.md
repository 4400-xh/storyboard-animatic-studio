# Animatic manifest

`animatic.json` is relative to the project folder. All media paths are relative to that folder and must remain inside it.

## Minimal example

```json
{
  "version": 1,
  "title": "Winter drive animatic",
  "width": 1080,
  "height": 1920,
  "fps": 24,
  "background": "#e7e1d5",
  "music": [
    {
      "id": "music-a",
      "label": "Candidate A",
      "path": "assets/music/candidate-a.mp3",
      "gain_db": -6,
      "loop": true,
      "fade_in": 0.3,
      "fade_out": 1.0,
      "in_point_seconds": 12.5
    }
  ],
  "audio_layers": [],
  "shots": [
    {
      "id": "shot-01",
      "label": "Cold morning",
      "image": "assets/storyboard/shot-01.png",
      "duration": 2.2,
      "camera": "push_in",
      "camera_amount": 0.035,
      "source": "STORYBOARD.md Frame 1",
      "notes": "Slow push."
    }
  ]
}
```

## Top-level fields

| Field | Required | Meaning |
| --- | --- | --- |
| `version` | recommended | Use `1`. |
| `title` | no | Shown in the studio. |
| `width`, `height` | yes | Output frame size. |
| `fps` | yes | Export frame rate; defaults to 24 in the tool. |
| `background` | no | Letterbox/canvas hex color. |
| `music` | no | Swappable music candidates. |
| `audio_layers` | no | Fixed dialogue, voiceover, ambience or sound effects. |
| `shots` | yes | Ordered shot array. |

## Shot fields

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | recommended | Stable unique identifier. |
| `label` | no | Human-readable shot name. |
| `image` | yes | PNG, JPG or WebP path. |
| `duration` | yes | Seconds on the timeline. This is the authoritative timing. |
| `camera` | no | `none` unless the source explicitly directs movement. |
| `camera_amount` | no | Movement strength, normally `0.02`–`0.06`; clamped by the tool. |
| `source` | no | Storyboard frame or script location. |
| `notes` | no | Handoff note, camera cue or timing rationale. |

### Camera vocabulary

- `none`: hard hold / cut.
- `push_in`: move closer.
- `pull_out`: move away.
- `pan_left`, `pan_right`: horizontal camera move.
- `tilt_up`, `tilt_down`: vertical camera move.
- `handheld`: restrained operator movement.
- `drift_left`, `drift_right`: slight directional drift.

Chinese cue aliases such as `推近`, `拉远`, `左摇`, `右摇`, `上摇`, `下摇` and `手持` are normalized automatically. Use the direction stated in the script; do not infer a move from visual style alone.

## Music fields

| Field | Meaning |
| --- | --- |
| `id` | Stable identifier used by `render --music`. |
| `label` | Button label in the studio. |
| `path` | Audio file path. |
| `gain_db` | Gain relative to fixed dialogue/SFX; default is `-6`. |
| `loop` | Loop short candidates to the end of the cut. |
| `fade_in`, `fade_out` | Seconds. |
| `in_point_seconds` | Source-audio time used at timeline `00:00.000`. Increase it to skip a long intro or select a later musical section. |

## Fixed audio fields

Use `audio_layers` for material that must not change when comparing music:

```json
{
  "id": "sfx",
  "label": "Production sound",
  "path": "assets/sfx-master.wav",
  "start": 0,
  "gain_db": 0,
  "loop": false
}
```

Voiceover or dialogue should be split per shot when possible. Keep each line on a fixed timeline. Do not retime the image sequence to a candidate music bed.

## Pacing report

The validator reports:

- total duration and frame counts;
- minimum, maximum, mean and spread;
- short (<1.5s), medium (1.5–2.5s) and long (>2.5s) shot counts;
- warnings for near-uniform timing, low variation, missing rhythm bands and excessive repeated durations.

The report is advisory for early work and becomes an export guard for clearly mechanical timing. Review it before delivery.

## Music hot-swap

The browser holds the active playhead while a candidate changes. It starts the newly selected track at that same elapsed time, leaving the fixed layers alone. Below the video scrubber, the active candidate exposes a BGM source timeline with the full-track waveform: the highlighted block is the fixed video duration and can be dragged across the song to choose its source in-point. Export starts the source track at that same in-point and uses the same shot timings; selecting a shorter track loops or trims it according to the manifest.

Waveform peaks are derived by FFmpeg, cached under `.animatic-cache/waveforms/`, embedded into static bundles by `bundle`, and do not require network audio analysis in the browser.
