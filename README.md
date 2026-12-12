# Storyboard Animatic Studio

A local Codex skill for turning ordered storyboard art into a timed animatic, comparing music candidates without moving the cut, and exporting review-ready videos.

The tool keeps storyboard images, shot timestamps and fixed audio synchronized while music is switched. It is intended for testing story logic and pacing before a project moves into production.

## Features

- Build an animatic from a folder of ordered still images.
- Assign narrative-aware timing to each shot.
- Preserve explicit camera directions without inventing motion on every frame.
- Hot-swap music at the current playhead.
- Check pacing and flag nearly uniform shot durations.
- Keep dialogue, voiceover and sound effects on fixed audio layers.
- Export one music version or all versions from the same locked edit.
- Generate a self-contained read-only review bundle.

## Requirements

- Python 3
- FFmpeg and FFprobe on `PATH`

The Python script uses only the standard library. FFmpeg performs audio probing, waveform generation and video export.

## Install as a Codex skill

Clone this repository directly into your Codex skills directory:

```bash
git clone https://github.com/4400-xh/storyboard-animatic-studio.git \
  "${CODEX_HOME:-$HOME/.codex}/skills/storyboard-animatic-studio"
```

Start a new Codex session after installation so the skill is discovered.

## Quick start

Create a project from storyboard images and optional music:

```bash
python3 scripts/storyboard_studio.py init ./my-animatic \
  --images ./boards \
  --music ./music
```

Edit `my-animatic/animatic.json` to set shot-specific durations, camera direction and audio layers. See [`references/manifest.md`](references/manifest.md) for the schema.

Validate the cut:

```bash
python3 scripts/storyboard_studio.py validate ./my-animatic
```

Open the local review studio:

```bash
python3 scripts/storyboard_studio.py serve ./my-animatic --port 8787
```

Render the selected music version, or compare every candidate:

```bash
python3 scripts/storyboard_studio.py render ./my-animatic --draft --music all
python3 scripts/storyboard_studio.py render ./my-animatic --music music-a
```

Create a shareable static review bundle:

```bash
python3 scripts/storyboard_studio.py bundle ./my-animatic --force
```

## Project layout

```text
storyboard-animatic-studio/
|-- SKILL.md
|-- agents/
|   `-- openai.yaml
|-- assets/
|   |-- studio.css
|   |-- studio.html
|   `-- studio.js
|-- references/
|   `-- manifest.md
`-- scripts/
    `-- storyboard_studio.py
```

## Privacy

The review studio binds to `127.0.0.1`. The skill does not upload storyboard images, audio or exports to a remote service. A share bundle is written locally and can be hosted separately if required.

## License

MIT
