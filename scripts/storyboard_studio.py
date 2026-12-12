#!/usr/bin/env python3
"""Storyboard Animatic Studio.

A dependency-free local preview server and FFmpeg renderer for turning an
ordered set of storyboard stills into a timed animatic with swappable music.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import mimetypes
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
from array import array
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote, unquote, urlparse


VERSION = "1.0.0"
MANIFEST_NAME = "animatic.json"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
CAMERA_ALIASES = {
    "none": "none",
    "hold": "none",
    "static": "none",
    "cut": "none",
    "固定": "none",
    "静止": "none",
    "push": "push_in",
    "push_in": "push_in",
    "push-in": "push_in",
    "dolly_in": "push_in",
    "推": "push_in",
    "推近": "push_in",
    "缓推": "push_in",
    "pull": "pull_out",
    "pull_out": "pull_out",
    "pull-out": "pull_out",
    "dolly_out": "pull_out",
    "拉": "pull_out",
    "拉远": "pull_out",
    "pan_left": "pan_left",
    "pan-left": "pan_left",
    "左摇": "pan_left",
    "向左摇": "pan_left",
    "pan_right": "pan_right",
    "pan-right": "pan_right",
    "右摇": "pan_right",
    "向右摇": "pan_right",
    "tilt_up": "tilt_up",
    "tilt-up": "tilt_up",
    "pan_up": "tilt_up",
    "上摇": "tilt_up",
    "tilt_down": "tilt_down",
    "tilt-down": "tilt_down",
    "pan_down": "tilt_down",
    "下摇": "tilt_down",
    "handheld": "handheld",
    "手持": "handheld",
    "drift_left": "drift_left",
    "drift-left": "drift_left",
    "drill_left": "drift_left",
    "drift_right": "drift_right",
    "drift-right": "drift_right",
}


class StudioError(RuntimeError):
    """A user-facing project or render error."""


def slugify(value: str) -> str:
    text = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", value, flags=re.UNICODE)
    return text.strip("-_").lower() or "item"


def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError as exc:
        raise StudioError(f"Manifest not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise StudioError(
            f"Invalid JSON in {path.name}: line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc
    if not isinstance(payload, dict):
        raise StudioError("The manifest root must be a JSON object.")
    return payload


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    temporary.replace(path)


def manifest_path(value: str | Path) -> Path:
    path = Path(value).expanduser().resolve()
    if path.is_dir():
        path = path / MANIFEST_NAME
    return path


def load_manifest(value: str | Path) -> tuple[Path, dict[str, Any]]:
    path = manifest_path(value)
    return path, load_json(path)


def resolve_asset(project_dir: Path, relative: str) -> Path:
    raw = Path(relative).expanduser()
    candidate = raw.resolve() if raw.is_absolute() else (project_dir / raw).resolve()
    try:
        candidate.relative_to(project_dir.resolve())
    except ValueError as exc:
        raise StudioError(f"Asset escapes the project folder: {relative}") from exc
    return candidate


def safe_media_path(project_dir: Path, relative: str) -> Path:
    return resolve_asset(project_dir, unquote(relative))


def normalize_camera(value: Any) -> str:
    if value is None:
        return "none"
    text = str(value).strip().lower()
    return CAMERA_ALIASES.get(text, text or "none")


def rhythm_report(shots: list[dict[str, Any]]) -> dict[str, Any]:
    durations = [float(shot.get("duration", 0)) for shot in shots]
    positive = [duration for duration in durations if duration > 0]
    if not positive:
        return {
            "total_seconds": 0,
            "shot_count": len(shots),
            "durations": [],
            "bands": {"short": 0, "medium": 0, "long": 0},
            "warnings": [{"code": "no_positive_durations", "message": "No positive shot durations."}],
        }

    short = sum(duration < 1.5 for duration in positive)
    medium = sum(1.5 <= duration <= 2.5 for duration in positive)
    long = sum(duration > 2.5 for duration in positive)
    spread = max(positive) - min(positive)
    mean = statistics.fmean(positive)
    deviation = statistics.pstdev(positive) if len(positive) > 1 else 0.0
    coefficient = deviation / mean if mean else 0.0
    rounded = [round(duration, 2) for duration in positive]
    most_common_count = max(rounded.count(value) for value in set(rounded))
    warnings: list[dict[str, str]] = []

    if len(positive) >= 4 and spread < 0.55:
        warnings.append(
            {
                "code": "uniform_timing",
                "message": "Shot lengths are nearly uniform. Redistribute timing by information, dialogue, action and pause before delivery.",
            }
        )
    elif len(positive) >= 5 and coefficient < 0.12:
        warnings.append(
            {
                "code": "low_timing_variation",
                "message": "Shot-length variation is low. Add intentional short beats and longer holds where the story needs them.",
            }
        )

    if len(positive) >= 5 and not (short and medium and long):
        warnings.append(
            {
                "code": "missing_rhythm_bands",
                "message": "The cut does not use short, medium and long shots together; verify that this is a deliberate choice.",
            }
        )

    if len(positive) >= 6 and most_common_count / len(positive) > 0.45:
        warnings.append(
            {
                "code": "repeated_duration",
                "message": "More than 45% of shots share the same rounded duration. Check for mechanical filling.",
            }
        )

    return {
        "total_seconds": round(sum(positive), 3),
        "shot_count": len(positive),
        "minimum": round(min(positive), 3),
        "maximum": round(max(positive), 3),
        "mean": round(mean, 3),
        "spread": round(spread, 3),
        "coefficient_of_variation": round(coefficient, 3),
        "durations": [round(duration, 3) for duration in durations],
        "bands": {"short": short, "medium": medium, "long": long},
        "warnings": warnings,
    }


def validate_project(path_value: str | Path) -> dict[str, Any]:
    path, payload = load_manifest(path_value)
    project_dir = path.parent
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    width = payload.get("width")
    height = payload.get("height")
    fps = payload.get("fps", 24)
    if not isinstance(width, int) or width < 16:
        errors.append({"code": "invalid_width", "message": "width must be an integer of at least 16."})
    if not isinstance(height, int) or height < 16:
        errors.append({"code": "invalid_height", "message": "height must be an integer of at least 16."})
    if not isinstance(fps, (int, float)) or fps <= 0 or fps > 120:
        errors.append({"code": "invalid_fps", "message": "fps must be between 0 and 120."})

    shots = payload.get("shots")
    if not isinstance(shots, list) or not shots:
        errors.append({"code": "missing_shots", "message": "shots must be a non-empty array."})
        shots = []

    seen_ids: set[str] = set()
    normalized_shots: list[dict[str, Any]] = []
    for index, raw_shot in enumerate(shots, start=1):
        if not isinstance(raw_shot, dict):
            errors.append(
                {"code": "invalid_shot", "message": f"Shot {index} must be an object."}
            )
            continue
        shot = dict(raw_shot)
        shot_id = str(shot.get("id") or f"shot-{index:02d}")
        if shot_id in seen_ids:
            errors.append(
                {"code": "duplicate_shot_id", "message": f"Duplicate shot id: {shot_id}."}
            )
        seen_ids.add(shot_id)
        try:
            duration = float(shot.get("duration"))
        except (TypeError, ValueError):
            duration = 0.0
        if not math.isfinite(duration) or duration <= 0:
            errors.append(
                {
                    "code": "invalid_duration",
                    "message": f"{shot_id}: duration must be a positive number of seconds.",
                }
            )

        image_value = shot.get("image")
        if not isinstance(image_value, str) or not image_value.strip():
            errors.append(
                {"code": "missing_image", "message": f"{shot_id}: image is required."}
            )
        else:
            try:
                image_path = resolve_asset(project_dir, image_value)
                if not image_path.is_file():
                    errors.append(
                        {
                            "code": "missing_image_file",
                            "message": f"{shot_id}: image not found: {image_value}",
                        }
                    )
            except StudioError as exc:
                errors.append({"code": "unsafe_image_path", "message": str(exc)})

        camera = normalize_camera(shot.get("camera"))
        if camera not in {
            "none",
            "push_in",
            "pull_out",
            "pan_left",
            "pan_right",
            "tilt_up",
            "tilt_down",
            "handheld",
            "drift_left",
            "drift_right",
        }:
            warnings.append(
                {
                    "code": "unknown_camera",
                    "message": f"{shot_id}: unknown camera '{camera}', render will use a static hold.",
                }
            )
            camera = "none"
        try:
            amount = float(shot.get("camera_amount", 0.035))
        except (TypeError, ValueError):
            amount = 0.035
        amount = min(max(amount, 0.0), 0.2)
        shot["id"] = shot_id
        shot["duration"] = round(max(duration, 0.0), 6)
        shot["camera"] = camera
        shot["camera_amount"] = amount
        normalized_shots.append(shot)

    music = payload.get("music", [])
    if music is None:
        music = []
    if not isinstance(music, list):
        errors.append({"code": "invalid_music", "message": "music must be an array."})
        music = []
    for index, track in enumerate(music, start=1):
        if not isinstance(track, dict):
            errors.append(
                {"code": "invalid_music_track", "message": f"Music track {index} must be an object."}
            )
            continue
        track_id = str(track.get("id") or f"music-{index:02d}")
        track_path = track.get("path")
        in_point = finite_number(track.get("in_point_seconds"), 0.0)
        if in_point < 0:
            warnings.append(
                {
                    "code": "negative_music_in_point",
                    "message": f"{track_id}: in_point_seconds is negative and will be treated as zero.",
                }
            )
        if not isinstance(track_path, str) or not track_path:
            errors.append(
                {"code": "missing_music_path", "message": f"{track_id}: music path is required."}
            )
        else:
            try:
                if not resolve_asset(project_dir, track_path).is_file():
                    errors.append(
                        {
                            "code": "missing_music_file",
                            "message": f"{track_id}: music not found: {track_path}",
                        }
                    )
            except StudioError as exc:
                errors.append({"code": "unsafe_music_path", "message": str(exc)})

    audio_layers = payload.get("audio_layers", [])
    if audio_layers is None:
        audio_layers = []
    if not isinstance(audio_layers, list):
        errors.append(
            {"code": "invalid_audio_layers", "message": "audio_layers must be an array."}
        )
    else:
        for index, layer in enumerate(audio_layers, start=1):
            if not isinstance(layer, dict):
                errors.append(
                    {
                        "code": "invalid_audio_layer",
                        "message": f"Audio layer {index} must be an object.",
                    }
                )
                continue
            layer_id = str(layer.get("id") or f"audio-{index:02d}")
            layer_path = layer.get("path")
            if not isinstance(layer_path, str) or not layer_path:
                errors.append(
                    {
                        "code": "missing_audio_path",
                        "message": f"{layer_id}: audio layer path is required.",
                    }
                )
            else:
                try:
                    if not resolve_asset(project_dir, layer_path).is_file():
                        errors.append(
                            {
                                "code": "missing_audio_file",
                                "message": f"{layer_id}: audio not found: {layer_path}",
                            }
                        )
                except StudioError as exc:
                    errors.append({"code": "unsafe_audio_path", "message": str(exc)})

    report = rhythm_report(normalized_shots)
    warnings.extend(report["warnings"])
    if not music:
        warnings.append(
            {
                "code": "no_music",
                "message": "No music candidates are configured yet. Add files in the studio or manifest.",
            }
        )

    return {
        "ok": not errors,
        "version": VERSION,
        "manifest": str(path),
        "project_dir": str(project_dir),
        "errors": errors,
        "warnings": warnings,
        "rhythm": report,
    }


def require_ffmpeg() -> None:
    for executable in ("ffmpeg", "ffprobe"):
        if shutil.which(executable) is None:
            raise StudioError(
                f"{executable} is required. Install FFmpeg and make sure it is available on PATH."
            )


def frame_windows(shots: list[dict[str, Any]], fps: float) -> list[int]:
    previous = 0
    cumulative = 0.0
    counts: list[int] = []
    for shot in shots:
        cumulative += float(shot["duration"])
        boundary = round(cumulative * fps)
        counts.append(max(boundary - previous, 1))
        previous = boundary
    return counts


def camera_filter(
    width: int,
    height: int,
    fps: float,
    frames: int,
    camera: str,
    amount: float,
    background: str,
) -> str:
    amount = min(max(amount, 0.0), 0.2)
    overscan = 1.0 + amount + 0.06
    scaled_width = max(1, int(round(width * overscan / 2) * 2))
    scaled_height = max(1, int(round(height * overscan / 2) * 2))
    source_width = width * 1.02
    source_height = height * 1.02
    # The 1.02 padding keeps the handwritten board edge visible even at the end
    # of a push-in. The real image is still fitted without stretching.
    base = (
        f"scale={int(round(source_width))}:{int(round(source_height))}:"
        "force_original_aspect_ratio=decrease,"
        f"pad={int(round(source_width))}:{int(round(source_height))}:"
        "(ow-iw)/2:(oh-ih)/2:"
        f"color={background},setsar=1,scale={scaled_width}:{scaled_height}:flags=lanczos"
    )
    progress = f"(on/{max(frames - 1, 1)})"
    center_x = "iw/2-(iw/zoom/2)"
    center_y = "ih/2-(ih/zoom/2)"

    if camera in {"none"}:
        zoom = "1"
        x_expr = center_x
        y_expr = center_y
    elif camera in {"push_in", "drift_left", "drift_right"}:
        zoom = f"1+{amount:.6f}*{progress}"
        x_expr = center_x
        y_expr = center_y
    elif camera == "pull_out":
        zoom = f"1+{amount:.6f}-{amount:.6f}*{progress}"
        x_expr = center_x
        y_expr = center_y
    elif camera == "pan_left":
        zoom = f"1+{amount:.6f}"
        x_expr = f"(iw-iw/zoom)*(1-{progress})"
        y_expr = center_y
    elif camera == "pan_right":
        zoom = f"1+{amount:.6f}"
        x_expr = f"(iw-iw/zoom)*{progress}"
        y_expr = center_y
    elif camera == "tilt_up":
        zoom = f"1+{amount:.6f}"
        x_expr = center_x
        y_expr = f"(ih-ih/zoom)*(1-{progress})"
    elif camera == "tilt_down":
        zoom = f"1+{amount:.6f}"
        x_expr = center_x
        y_expr = f"(ih-ih/zoom)*{progress}"
    elif camera == "handheld":
        zoom = f"1+{max(amount, 0.018):.6f}"
        jitter_x = max(1.0, width * amount / 5)
        jitter_y = max(1.0, height * amount / 9)
        x_expr = (
            "max(0,min(iw-iw/zoom,"
            f"{center_x}+sin(on*0.73)*{jitter_x:.3f}))"
        )
        y_expr = (
            "max(0,min(ih-ih/zoom,"
            f"{center_y}+cos(on*0.51)*{jitter_y:.3f}))"
        )
    else:
        zoom = "1"
        x_expr = center_x
        y_expr = center_y

    return (
        f"{base},zoompan=z='{zoom}':x='{x_expr}':y='{y_expr}':"
        f"d={frames}:s={width}x{height}:fps={fps},format=yuv420p"
    )


def run_command(command: list[str]) -> None:
    process = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if process.returncode != 0:
        details = process.stderr.strip().splitlines()
        tail = "\n".join(details[-12:]) if details else "FFmpeg returned no details."
        raise StudioError(f"Command failed:\n{' '.join(command[:8])} ...\n{tail}")


def render_clip(
    source: Path,
    destination: Path,
    shot: dict[str, Any],
    frames: int,
    width: int,
    height: int,
    fps: float,
    background: str,
    draft: bool,
) -> None:
    video_filter = camera_filter(
        width,
        height,
        fps,
        frames,
        shot["camera"],
        shot["camera_amount"],
        background,
    )
    preset = "ultrafast" if draft else "medium"
    crf = "24" if draft else "18"
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-vf",
        video_filter,
        "-frames:v",
        str(frames),
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        crf,
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-movflags",
        "+faststart",
        str(destination),
    ]
    run_command(command)


def concat_clips(clips: list[Path], destination: Path, tmp_dir: Path) -> None:
    concat_file = tmp_dir / "concat.txt"
    with concat_file.open("w", encoding="utf-8") as handle:
        for clip in clips:
            escaped = str(clip.resolve()).replace("'", "'\\''")
            handle.write(f"file '{escaped}'\n")
    run_command(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_file),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(destination),
        ]
    )


def finite_number(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def audio_filter_for(
    input_index: int,
    total_duration: float,
    gain_db: float,
    timeline_start: float,
    fade_in: float,
    fade_out: float,
    source_in: float = 0.0,
) -> str:
    remaining = max(total_duration - max(timeline_start, 0.0), 0.01)
    source_in = max(source_in, 0.0)
    pieces = [
        f"atrim=start={source_in:.6f}:duration={remaining:.6f}",
        "asetpts=PTS-STARTPTS",
    ]
    if timeline_start > 0:
        pieces.append(f"adelay={round(timeline_start * 1000)}:all=1")
    pieces.append(f"volume={gain_db:.3f}dB")
    if fade_in > 0:
        pieces.append(f"afade=t=in:st=0:d={fade_in:.6f}")
    if fade_out > 0:
        fade_start = max(total_duration - fade_out, 0.0)
        pieces.append(
            f"afade=t=out:st={fade_start:.6f}:d={min(fade_out, total_duration):.6f}"
        )
    pieces.append(
        f"apad=whole_dur={total_duration:.6f},atrim=duration={total_duration:.6f}"
    )
    return f"[{input_index}:a]" + ",".join(pieces)


def mix_audio(
    video_path: Path,
    audio_layers: list[dict[str, Any]],
    destination: Path,
    total_duration: float,
    draft: bool,
) -> None:
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video_path),
    ]
    filters: list[str] = []
    labels: list[str] = []
    for layer in audio_layers:
        if layer.get("loop"):
            command.extend(["-stream_loop", "-1"])
        command.extend(["-i", str(layer["_resolved_path"])])
        input_index = len(labels) + 1
        expression = audio_filter_for(
            input_index,
            total_duration,
            finite_number(layer.get("gain_db"), -6.0 if layer.get("kind") == "music" else 0.0),
            finite_number(layer.get("start"), 0.0),
            finite_number(layer.get("fade_in"), 0.0),
            finite_number(layer.get("fade_out"), 0.0),
            finite_number(layer.get("in_point_seconds"), 0.0),
        )
        label = f"a{len(labels)}"
        filters.append(f"{expression}[{label}]")
        labels.append(f"[{label}]")

    if not labels:
        raise StudioError("mix_audio called without audio layers.")

    if len(labels) == 1:
        filters.append(f"{labels[0]}alimiter=limit=0.95[aout]")
    else:
        filters.append(
            "".join(labels)
            + f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,"
            "alimiter=limit=0.95[aout]"
        )

    command.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "160k" if draft else "256k",
            "-ar",
            "48000",
            "-t",
            f"{total_duration:.6f}",
            "-movflags",
            "+faststart",
            str(destination),
        ]
    )
    run_command(command)


def probe_media(path: Path) -> dict[str, Any]:
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration,size:stream=codec_name,width,height,r_frame_rate",
        "-of",
        "json",
        str(path),
    ]
    process = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if process.returncode != 0:
        raise StudioError(process.stderr.strip() or f"Could not probe {path.name}.")
    return json.loads(process.stdout)


def waveform_peaks(
    audio_path: Path,
    cache_dir: Path,
    buckets: int = 720,
) -> list[float]:
    """Return a compact normalized peak envelope for the full source track."""
    if shutil.which("ffmpeg") is None:
        return []
    stat = audio_path.stat()
    cache_key = hashlib.sha1(
        f"{audio_path.resolve()}:{stat.st_mtime_ns}:{stat.st_size}:{buckets}".encode("utf-8")
    ).hexdigest()
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{cache_key}.json"
    if cache_file.is_file():
        try:
            cached = load_json(cache_file)
            peaks = cached.get("peaks")
            if isinstance(peaks, list) and peaks:
                return [float(value) for value in peaks]
        except (StudioError, ValueError, TypeError):
            pass

    process = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(audio_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "1000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if process.returncode != 0:
        return []
    usable_length = len(process.stdout) - (len(process.stdout) % 2)
    if usable_length <= 0:
        return []
    samples = array("h")
    samples.frombytes(process.stdout[:usable_length])
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return []

    bucket_count = min(max(int(buckets), 64), 2048)
    width = len(samples) / bucket_count
    raw_peaks: list[float] = []
    for index in range(bucket_count):
        start = int(index * width)
        end = max(int((index + 1) * width), start + 1)
        chunk = samples[start:end]
        peak = max((abs(value) for value in chunk), default=0) / 32768.0
        raw_peaks.append(peak)
    ordered = sorted(raw_peaks)
    reference = ordered[int((len(ordered) - 1) * 0.97)] or max(ordered) or 1.0
    peaks = [
        round(min(1.0, (peak / reference) ** 0.72), 4)
        for peak in raw_peaks
    ]
    write_json(
        cache_file,
        {
            "source_duration_seconds": round(len(samples) / 1000.0, 3),
            "buckets": bucket_count,
            "peaks": peaks,
        },
    )
    return peaks


def resolved_audio_layers(
    project_dir: Path,
    music: dict[str, Any] | None,
    fixed_layers: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    if music:
        layer = dict(music)
        layer["kind"] = "music"
        layer["start"] = 0.0
        layer["in_point_seconds"] = max(
            finite_number(layer.get("in_point_seconds"), 0.0), 0.0
        )
        layer["loop"] = bool(layer.get("loop", True))
        layer["_resolved_path"] = resolve_asset(project_dir, str(layer["path"]))
        output.append(layer)
    for raw_layer in fixed_layers:
        layer = dict(raw_layer)
        layer["kind"] = layer.get("kind", "audio")
        layer["_resolved_path"] = resolve_asset(project_dir, str(layer["path"]))
        output.append(layer)
    return output


def render_project(
    manifest_value: str | Path,
    music_choice: str = "all",
    output_value: str | Path | None = None,
    draft: bool = False,
    allow_uniform: bool = False,
    progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    require_ffmpeg()
    path, payload = load_manifest(manifest_value)
    report = validate_project(path)
    errors = report["errors"]
    if errors:
        messages = "\n".join(f"- {item['message']}" for item in errors)
        raise StudioError(f"Project validation failed:\n{messages}")
    warning_codes = {item["code"] for item in report["warnings"]}
    if "uniform_timing" in warning_codes and not allow_uniform:
        raise StudioError(
            "The cut has nearly uniform shot lengths. Redistribute timing before export, "
            "or pass --allow-uniform to override deliberately."
        )

    project_dir = path.parent
    output_dir = (
        Path(output_value).expanduser().resolve()
        if output_value
        else project_dir / "animatic-renders"
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    shots = payload["shots"]
    fps = float(payload.get("fps", 24))
    width = int(payload["width"])
    height = int(payload["height"])
    background = str(payload.get("background", "#171717")).replace("#", "0x")
    total_duration = sum(float(shot["duration"]) for shot in shots)
    counts = frame_windows(shots, fps)

    music_tracks = payload.get("music", []) or []
    if music_choice == "all":
        selected_music: list[dict[str, Any] | None] = music_tracks or [None]
    else:
        selected_music = [
            track for track in music_tracks if str(track.get("id")) == music_choice
        ]
        if not selected_music:
            available = ", ".join(str(track.get("id")) for track in music_tracks) or "none"
            raise StudioError(
                f"Music track '{music_choice}' was not found. Available tracks: {available}."
            )

    temp_parent = project_dir / ".animatic-tmp"
    temp_parent.mkdir(parents=True, exist_ok=True)
    outputs: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="render-", dir=temp_parent) as temporary:
        tmp_dir = Path(temporary)
        clips: list[Path] = []
        for index, (shot, frames) in enumerate(zip(shots, counts), start=1):
            if progress:
                progress(
                    (index - 1) / max(len(shots) + len(selected_music), 1) * 0.82,
                    f"Rendering shot {index}/{len(shots)}",
                )
            source = resolve_asset(project_dir, str(shot["image"]))
            clip_path = tmp_dir / f"{index:03d}.mp4"
            render_clip(
                source,
                clip_path,
                shot,
                frames,
                width,
                height,
                fps,
                background,
                draft,
            )
            clips.append(clip_path)

        video_only = tmp_dir / "video-only.mp4"
        concat_clips(clips, video_only, tmp_dir)

        base_jobs = len(shots)
        total_jobs = base_jobs + len(selected_music)
        for index, music in enumerate(selected_music):
            if not music:
                fixed_layers = payload.get("audio_layers", []) or []
                if fixed_layers:
                    if progress:
                        progress(
                            (base_jobs + index) / total_jobs * 0.96,
                            "Mixing fixed audio layers",
                        )
                    silent_output = output_dir / "animatic_no_music.mp4"
                    mix_audio(
                        video_only,
                        resolved_audio_layers(project_dir, None, fixed_layers),
                        silent_output,
                        total_duration,
                        draft,
                    )
                else:
                    silent_output = output_dir / "animatic_silent.mp4"
                    shutil.copyfile(video_only, silent_output)
                outputs.append(
                    {
                        "music_id": None,
                        "music_label": "No music" if fixed_layers else "Silent",
                        "path": str(silent_output),
                        "probe": probe_media(silent_output),
                    }
                )
                continue
            if progress:
                progress(
                    (base_jobs + index) / total_jobs * 0.96,
                    f"Mixing {music.get('label') or music.get('id')}",
                )
            layers = resolved_audio_layers(
                project_dir, dict(music), payload.get("audio_layers", []) or []
            )
            music_slug = slugify(str(music.get("id") or music.get("label") or f"music-{index + 1}"))
            destination = output_dir / f"animatic_{music_slug}.mp4"
            mix_audio(video_only, layers, destination, total_duration, draft)
            outputs.append(
                {
                    "music_id": music.get("id"),
                    "music_label": music.get("label") or music.get("id"),
                    "music_in_point_seconds": finite_number(
                        music.get("in_point_seconds"), 0.0
                    ),
                    "path": str(destination),
                    "probe": probe_media(destination),
                }
            )

    render_report = {
        "ok": True,
        "version": VERSION,
        "manifest": str(path),
        "draft": draft,
        "width": width,
        "height": height,
        "fps": fps,
        "total_seconds": round(total_duration, 3),
        "shot_frame_counts": counts,
        "rhythm": report["rhythm"],
        "warnings": report["warnings"],
        "outputs": outputs,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    write_json(output_dir / "render-report.json", render_report)
    if progress:
        progress(1.0, "Render complete")
    return render_report


def bundle_project(
    manifest_value: str | Path,
    output_value: str | Path | None = None,
    create_zip: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Create a read-only static review site that needs no Python server."""
    path, payload = load_manifest(manifest_value)
    validation = validate_project(path)
    if validation["errors"]:
        messages = "\n".join(f"- {item['message']}" for item in validation["errors"])
        raise StudioError(f"Project validation failed:\n{messages}")

    project_dir = path.parent
    output_dir = (
        Path(output_value).expanduser().resolve()
        if output_value
        else project_dir / "animatic-share"
    )
    if output_dir.exists() and not force:
        raise StudioError(
            f"Share folder already exists: {output_dir}. Pass --force to replace it."
        )
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    app_assets = Path(__file__).resolve().parent.parent / "assets"
    shutil.copy2(app_assets / "studio.css", output_dir / "studio.css")
    shutil.copy2(app_assets / "studio.js", output_dir / "studio.js")
    index_html = (app_assets / "studio.html").read_text(encoding="utf-8")
    index_html = index_html.replace(
        'href="/assets/studio.css"', 'href="./studio.css"'
    )
    index_html = index_html.replace(
        '<script src="/assets/studio.js"></script>',
        '<script src="./project-data.js"></script>\n    <script src="./studio.js"></script>',
    )
    (output_dir / "index.html").write_text(index_html, encoding="utf-8")

    media_root = output_dir / "media"
    media_root.mkdir(parents=True, exist_ok=True)
    copied: set[Path] = set()

    def copy_media(relative: str) -> str:
        source = resolve_asset(project_dir, relative)
        if not source.is_file():
            raise StudioError(f"Referenced media does not exist: {relative}")
        target = (media_root / Path(relative)).resolve()
        try:
            target.relative_to(media_root.resolve())
        except ValueError as exc:
            raise StudioError(f"Unsafe media path: {relative}") from exc
        if target not in copied:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            copied.add(target)
        return target.relative_to(output_dir).as_posix()

    shared_payload = dict(payload)
    shared_shots: list[dict[str, Any]] = []
    for raw_shot in payload.get("shots", []):
        shot = dict(raw_shot)
        media_path = copy_media(str(shot["image"]))
        shot["image"] = media_path
        shot["media_url"] = quote(media_path, safe="/")
        shared_shots.append(shot)
    shared_payload["shots"] = shared_shots

    for group, key in (("music", "path"), ("audio_layers", "path")):
        shared_items: list[dict[str, Any]] = []
        for raw_item in payload.get(group, []) or []:
            item = dict(raw_item)
            source_media = resolve_asset(project_dir, str(item[key]))
            media_path = copy_media(str(item[key]))
            item[key] = media_path
            item["media_url"] = quote(media_path, safe="/")
            if group == "music":
                item["waveform_peaks"] = waveform_peaks(
                    source_media,
                    project_dir / ".animatic-cache" / "waveforms",
                )
            shared_items.append(item)
        shared_payload[group] = shared_items

    shared_validation = dict(validation)
    shared_validation["manifest"] = "animatic.json"
    shared_validation["project_dir"] = "."
    shared_data = {
        "ok": validation["ok"],
        "version": VERSION,
        "manifest": "animatic.json",
        "project_dir": ".",
        "payload": shared_payload,
        "validation": shared_validation,
        "bundle": True,
    }
    encoded = json.dumps(shared_data, ensure_ascii=False, indent=2).replace(
        "</", "<\\/"
    )
    (output_dir / "project-data.js").write_text(
        "window.__ANIMATIC_PROJECT_DATA__ = " + encoded + ";\n",
        encoding="utf-8",
    )
    write_json(output_dir / "animatic.json", shared_payload)

    zip_path: Path | None = None
    if create_zip:
        zip_path = output_dir.with_suffix(".zip")
        archive_base = zip_path.with_suffix("")
        archive = shutil.make_archive(
            str(archive_base),
            "zip",
            root_dir=output_dir.parent,
            base_dir=output_dir.name,
        )
        zip_path = Path(archive)

    return {
        "ok": True,
        "version": VERSION,
        "folder": str(output_dir),
        "zip": str(zip_path) if zip_path else None,
        "copied_media_files": len(copied),
        "shot_count": len(shared_shots),
        "music_count": len(shared_payload.get("music", [])),
        "url": "index.html",
    }


def init_project(
    destination_value: str | Path,
    images_value: str | Path,
    music_value: str | Path | None = None,
    durations_value: str | None = None,
    width: int = 1080,
    height: int = 1920,
    fps: float = 24,
) -> Path:
    destination = Path(destination_value).expanduser().resolve()
    images_dir = Path(images_value).expanduser().resolve()
    if not images_dir.is_dir():
        raise StudioError(f"Images folder not found: {images_dir}")
    images = sorted(
        path for path in images_dir.iterdir() if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )
    if not images:
        raise StudioError("No PNG/JPG/WebP images were found.")

    destination.mkdir(parents=True, exist_ok=True)
    board_destination = destination / "assets" / "storyboard"
    board_destination.mkdir(parents=True, exist_ok=True)
    copied_images: list[Path] = []
    for image in images:
        target = board_destination / image.name
        if image.resolve() != target.resolve():
            shutil.copy2(image, target)
        copied_images.append(target)

    durations: list[float]
    if durations_value:
        try:
            durations = [float(value.strip()) for value in durations_value.split(",") if value.strip()]
        except ValueError as exc:
            raise StudioError("--durations must be comma-separated numbers, e.g. 2.0,1.2,3.4") from exc
        if len(durations) != len(images):
            raise StudioError(
                f"Received {len(durations)} durations for {len(images)} images. They must match."
            )
    else:
        durations = [2.5 for _ in images]

    music: list[dict[str, Any]] = []
    if music_value:
        music_dir = Path(music_value).expanduser().resolve()
        if not music_dir.is_dir():
            raise StudioError(f"Music folder not found: {music_dir}")
        music_destination = destination / "assets" / "music"
        music_destination.mkdir(parents=True, exist_ok=True)
        for index, path in enumerate(
            sorted(
                item
                for item in music_dir.iterdir()
                if item.is_file() and item.suffix.lower() in AUDIO_SUFFIXES
            ),
            start=1,
        ):
            target = music_destination / path.name
            if path.resolve() != target.resolve():
                shutil.copy2(path, target)
            music.append(
                {
                    "id": f"music-{index:02d}",
                    "label": path.stem,
                    "path": os.path.relpath(target, destination),
                    "gain_db": -6,
                    "loop": True,
                    "fade_in": 0.3,
                    "fade_out": 1.0,
                }
            )

    payload: dict[str, Any] = {
        "version": 1,
        "title": destination.name,
        "width": width,
        "height": height,
        "fps": fps,
        "background": "#171717",
        "music": music,
        "audio_layers": [],
        "shots": [
            {
                "id": f"shot-{index:02d}",
                "image": os.path.relpath(image, destination),
                "duration": durations[index - 1],
                "camera": "none",
                "camera_amount": 0.035,
                "source": "",
            }
            for index, image in enumerate(copied_images, start=1)
        ],
    }
    target = destination / MANIFEST_NAME
    if target.exists():
        raise StudioError(f"Refusing to overwrite existing manifest: {target}")
    write_json(target, payload)
    return target


@dataclass
class RenderJob:
    id: str
    status: str = "queued"
    progress: float = 0.0
    message: str = "Queued"
    started_at: float = 0.0
    finished_at: float | None = None
    result: dict[str, Any] | None = None
    error: str | None = None


JOBS: dict[str, RenderJob] = {}
JOBS_LOCK = threading.Lock()


class StudioHandler(BaseHTTPRequestHandler):
    server_version = f"StoryboardAnimaticStudio/{VERSION}"

    @property
    def project_manifest(self) -> Path:
        return self.server.project_manifest  # type: ignore[attr-defined]

    @property
    def app_assets(self) -> Path:
        return self.server.app_assets  # type: ignore[attr-defined]

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def _send_bytes(
        self,
        payload: bytes,
        content_type: str,
        status: int = HTTPStatus.OK,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for name, value in extra_headers.items():
                self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status)

    def _send_error_json(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        self._send_json({"ok": False, "error": message}, status)

    def _project_payload(self) -> dict[str, Any]:
        path, payload = load_manifest(self.project_manifest)
        project_dir = path.parent
        validation = validate_project(path)
        response_payload = dict(payload)
        response_payload.update(
            {
                "shots": [
                {
                    **shot,
                    "media_url": "",
                }
                for shot in (payload.get("shots") or [])
                if isinstance(shot, dict)
                ],
                "music": [
                {
                    **track,
                    "media_url": "",
                }
                for track in (payload.get("music") or [])
                if isinstance(track, dict)
                ],
                "audio_layers": [
                {
                    **layer,
                    "media_url": "",
                }
                for layer in (payload.get("audio_layers") or [])
                if isinstance(layer, dict)
                ],
            }
        )
        # quote() belongs here so spaces and Chinese filenames survive the query string.
        from urllib.parse import quote

        media_key = {"shots": "image", "music": "path", "audio_layers": "path"}
        for group, key in media_key.items():
            for item in response_payload[group]:
                item["media_url"] = f"/media?path={quote(str(item.get(key, '')), safe='/')}"
                if group == "music":
                    try:
                        item["waveform_peaks"] = waveform_peaks(
                            resolve_asset(project_dir, str(item.get("path", ""))),
                            project_dir / ".animatic-cache" / "waveforms",
                        )
                    except (StudioError, OSError):
                        item["waveform_peaks"] = []
        return {
            "ok": validation["ok"],
            "manifest": str(path),
            "project_dir": str(project_dir),
            "payload": response_payload,
            "validation": validation,
            "version": VERSION,
        }

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/":
                body = (self.app_assets / "studio.html").read_bytes()
                self._send_bytes(body, "text/html; charset=utf-8")
                return
            if parsed.path.startswith("/assets/"):
                name = parsed.path.removeprefix("/assets/")
                asset = (self.app_assets / name).resolve()
                try:
                    asset.relative_to(self.app_assets.resolve())
                except ValueError:
                    self._send_error_json("Invalid asset path.", HTTPStatus.FORBIDDEN)
                    return
                if not asset.is_file():
                    self._send_error_json("Asset not found.", HTTPStatus.NOT_FOUND)
                    return
                content_type = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
                self._send_bytes(asset.read_bytes(), content_type)
                return
            if parsed.path == "/api/project":
                self._send_json(self._project_payload())
                return
            if parsed.path == "/api/report":
                self._send_json(validate_project(self.project_manifest))
                return
            if parsed.path.startswith("/api/jobs/"):
                job_id = parsed.path.rsplit("/", 1)[-1]
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                    if not job:
                        self._send_error_json("Render job not found.", HTTPStatus.NOT_FOUND)
                        return
                    self._send_json(
                        {
                            "ok": True,
                            "id": job.id,
                            "status": job.status,
                            "progress": round(job.progress, 4),
                            "message": job.message,
                            "error": job.error,
                            "result": job.result,
                        }
                    )
                return
            if parsed.path == "/media":
                query = parse_qs(parsed.query)
                relative = (query.get("path") or [""])[0]
                if not relative:
                    self._send_error_json("Missing media path.", HTTPStatus.BAD_REQUEST)
                    return
                media_path = safe_media_path(self.project_manifest.parent, relative)
                if not media_path.is_file():
                    self._send_error_json("Media not found.", HTTPStatus.NOT_FOUND)
                    return
                self._serve_file(media_path)
                return
            self._send_error_json("Not found.", HTTPStatus.NOT_FOUND)
        except StudioError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _serve_file(self, path: Path) -> None:
        size = path.stat().st_size
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        range_header = self.headers.get("Range")
        if not range_header:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "private, max-age=60")
            self.end_headers()
            if self.command != "HEAD":
                with path.open("rb") as handle:
                    shutil.copyfileobj(handle, self.wfile)
            return

        match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
        if not match:
            self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            return
        start_text, end_text = match.groups()
        if start_text:
            start = int(start_text)
            end = int(end_text) if end_text else size - 1
        else:
            length = int(end_text or 0)
            start = max(size - length, 0)
            end = size - 1
        end = min(end, size - 1)
        if start > end or start >= size:
            self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            return
        length = end - start + 1
        self.send_response(HTTPStatus.PARTIAL_CONTENT)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=60")
        self.end_headers()
        if self.command != "HEAD":
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(1024 * 256, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/render":
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                job = self._start_render(
                    music_choice=str(body.get("music", "all")),
                    draft=bool(body.get("draft", True)),
                    allow_uniform=bool(body.get("allow_uniform", False)),
                )
                self._send_json({"ok": True, "job_id": job.id, "status": job.status})
                return
            if parsed.path == "/api/music":
                query = parse_qs(parsed.query)
                raw_name = unquote((query.get("name") or ["music.mp3"])[0])
                self._upload_music(raw_name)
                return
            if parsed.path == "/api/music-offset":
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                self._update_music_offset(
                    str(body.get("id", "")),
                    finite_number(body.get("in_point_seconds"), 0.0),
                )
                return
            self._send_error_json("Not found.", HTTPStatus.NOT_FOUND)
        except (StudioError, json.JSONDecodeError) as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _update_music_offset(self, track_id: str, in_point_seconds: float) -> None:
        path, payload = load_manifest(self.project_manifest)
        project_dir = path.parent
        tracks = payload.get("music", []) or []
        track = next(
            (item for item in tracks if isinstance(item, dict) and str(item.get("id")) == track_id),
            None,
        )
        if track is None:
            raise StudioError(f"Music track not found: {track_id or '(empty id)'}")
        media_path = resolve_asset(project_dir, str(track.get("path", "")))
        probe = probe_media(media_path)
        source_duration = finite_number(probe.get("format", {}).get("duration"), 0.0)
        total_duration = sum(
            float(shot.get("duration", 0))
            for shot in payload.get("shots", [])
            if isinstance(shot, dict)
        )
        maximum = max(source_duration - total_duration, 0.0)
        clamped = round(min(max(in_point_seconds, 0.0), maximum), 3)
        track["in_point_seconds"] = clamped
        write_json(path, payload)
        self._send_json(
            {
                "ok": True,
                "id": track_id,
                "in_point_seconds": clamped,
                "maximum_in_point_seconds": round(maximum, 3),
                "source_duration_seconds": round(source_duration, 3),
                "timeline_duration_seconds": round(total_duration, 3),
            }
        )

    def _upload_music(self, raw_name: str) -> None:
        suffix = Path(raw_name).suffix.lower()
        if suffix not in AUDIO_SUFFIXES:
            raise StudioError("Music must be MP3, WAV, M4A, AAC, OGG or FLAC.")
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            raise StudioError("The uploaded music file is empty.")
        if length > 500 * 1024 * 1024:
            raise StudioError("Music uploads are limited to 500 MB.")

        path, payload = load_manifest(self.project_manifest)
        project_dir = path.parent
        music_dir = project_dir / "assets" / "music"
        music_dir.mkdir(parents=True, exist_ok=True)
        base = slugify(Path(raw_name).stem)[:80]
        candidate = music_dir / f"{base}{suffix}"
        counter = 2
        while candidate.exists():
            candidate = music_dir / f"{base}-{counter}{suffix}"
            counter += 1
        with candidate.open("wb") as handle:
            remaining = length
            while remaining > 0:
                chunk = self.rfile.read(min(1024 * 512, remaining))
                if not chunk:
                    break
                handle.write(chunk)
                remaining -= len(chunk)
        if remaining:
            candidate.unlink(missing_ok=True)
            raise StudioError("Upload was interrupted.")

        tracks = payload.setdefault("music", [])
        used_ids = {str(track.get("id")) for track in tracks if isinstance(track, dict)}
        base_id = slugify(candidate.stem)
        track_id = base_id
        counter = 2
        while track_id in used_ids:
            track_id = f"{base_id}-{counter}"
            counter += 1
        tracks.append(
            {
                "id": track_id,
                "label": Path(raw_name).stem,
                "path": os.path.relpath(candidate, project_dir),
                "gain_db": -6,
                "loop": True,
                "fade_in": 0.3,
                "fade_out": 1.0,
            }
        )
        write_json(path, payload)
        self._send_json({"ok": True, "track_id": track_id, "filename": candidate.name})

    def _start_render(
        self, music_choice: str, draft: bool, allow_uniform: bool
    ) -> RenderJob:
        job = RenderJob(id=uuid.uuid4().hex[:12], started_at=time.time())
        with JOBS_LOCK:
            JOBS[job.id] = job

        def worker() -> None:
            job.status = "running"
            job.message = "Preparing"

            def progress(fraction: float, message: str) -> None:
                job.progress = max(0.0, min(1.0, fraction))
                job.message = message

            try:
                job.result = render_project(
                    self.project_manifest,
                    music_choice=music_choice,
                    draft=draft,
                    allow_uniform=allow_uniform,
                    progress=progress,
                )
                job.status = "complete"
                job.progress = 1.0
                job.message = "Render complete"
            except Exception as exc:  # The local UI must show every failure.
                job.status = "failed"
                job.error = str(exc)
                job.message = "Render failed"
                job.result = {
                    "traceback": traceback.format_exc(limit=8),
                }
            finally:
                job.finished_at = time.time()

        threading.Thread(target=worker, name=f"render-{job.id}", daemon=True).start()
        return job


def serve(manifest_value: str | Path, port: int, open_browser: bool) -> None:
    path = manifest_path(manifest_value)
    if not path.is_file():
        raise StudioError(f"Manifest not found: {path}")
    validate_project(path)
    app_assets = Path(__file__).resolve().parent.parent / "assets"
    if not (app_assets / "studio.html").is_file():
        raise StudioError(f"Studio assets not found: {app_assets}")
    server = ThreadingHTTPServer(("127.0.0.1", port), StudioHandler)
    server.project_manifest = path  # type: ignore[attr-defined]
    server.app_assets = app_assets  # type: ignore[attr-defined]
    url = f"http://127.0.0.1:{port}/"
    print(f"Storyboard Animatic Studio: {url}")
    print(f"Project: {path}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


def print_validation(report: dict[str, Any]) -> None:
    status = "PASS" if report["ok"] else "FAIL"
    print(f"{status}: {report['manifest']}")
    rhythm = report["rhythm"]
    print(
        f"{rhythm['shot_count']} shots • {rhythm['total_seconds']:.3f}s • "
        f"min {rhythm['minimum']:.3f}s / max {rhythm['maximum']:.3f}s"
    )
    print(
        "Pacing bands: "
        f"{rhythm['bands']['short']} short, "
        f"{rhythm['bands']['medium']} medium, "
        f"{rhythm['bands']['long']} long"
    )
    for item in report["errors"]:
        print(f"ERROR {item['code']}: {item['message']}")
    for item in report["warnings"]:
        print(f"WARN  {item['code']}: {item['message']}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="storyboard-studio",
        description="Preview and render a storyboard animatic with hot-swappable music.",
    )
    parser.add_argument("--version", action="version", version=VERSION)
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Create a manifest from an image folder.")
    init_parser.add_argument("project", help="Project output directory.")
    init_parser.add_argument("--images", required=True, help="Folder containing ordered storyboard images.")
    init_parser.add_argument("--music", help="Optional folder containing alternate music files.")
    init_parser.add_argument(
        "--durations",
        help="Comma-separated per-shot durations. Strongly recommended; defaults to 2.5s each.",
    )
    init_parser.add_argument("--width", type=int, default=1080)
    init_parser.add_argument("--height", type=int, default=1920)
    init_parser.add_argument("--fps", type=float, default=24)

    validate_parser = subparsers.add_parser("validate", help="Validate a project and check shot rhythm.")
    validate_parser.add_argument("project")
    validate_parser.add_argument("--json", action="store_true")

    report_parser = subparsers.add_parser("report", help="Print the pacing report.")
    report_parser.add_argument("project")
    report_parser.add_argument("--json", action="store_true")

    serve_parser = subparsers.add_parser("serve", help="Open the local preview studio.")
    serve_parser.add_argument("project")
    serve_parser.add_argument("--port", type=int, default=8787)
    serve_parser.add_argument("--open", action="store_true", help="Open the browser after startup.")

    render_parser = subparsers.add_parser("render", help="Render one or all music variants.")
    render_parser.add_argument("project")
    render_parser.add_argument("--music", default="all", help="Music id or 'all'.")
    render_parser.add_argument("--output", help="Output directory.")
    render_parser.add_argument("--draft", action="store_true", help="Faster, smaller iteration encode.")
    render_parser.add_argument(
        "--allow-uniform",
        action="store_true",
        help="Permit export even when the shot rhythm checker reports uniform timing.",
    )
    render_parser.add_argument("--json", action="store_true")

    bundle_parser = subparsers.add_parser(
        "bundle", help="Create a read-only static review site for sharing."
    )
    bundle_parser.add_argument("project")
    bundle_parser.add_argument("--output", help="Output folder; defaults to <project>/animatic-share.")
    bundle_parser.add_argument("--no-zip", action="store_true", help="Do not create the ZIP archive.")
    bundle_parser.add_argument("--force", action="store_true", help="Replace an existing share folder.")
    bundle_parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            target = init_project(
                args.project,
                args.images,
                music_value=args.music,
                durations_value=args.durations,
                width=args.width,
                height=args.height,
                fps=args.fps,
            )
            print(f"Created {target}")
            print("Edit shot durations and camera cues in the manifest before delivery.")
            return 0
        if args.command == "validate":
            report = validate_project(args.project)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print_validation(report)
            return 0 if report["ok"] else 1
        if args.command == "report":
            report = validate_project(args.project)
            print(
                json.dumps(report["rhythm"], ensure_ascii=False, indent=2)
                if args.json
                else json.dumps(report["rhythm"], ensure_ascii=False, indent=2)
            )
            return 0
        if args.command == "serve":
            serve(args.project, args.port, args.open)
            return 0
        if args.command == "bundle":
            result = bundle_project(
                args.project,
                output_value=args.output,
                create_zip=not args.no_zip,
                force=args.force,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else "")
            if not args.json:
                print(f"Share folder: {result['folder']}")
                if result["zip"]:
                    print(f"Share ZIP: {result['zip']}")
                print("Open index.html directly, or upload the folder/ZIP to any static host.")
            return 0
        if args.command == "render":
            result = render_project(
                args.project,
                music_choice=args.music,
                output_value=args.output,
                draft=args.draft,
                allow_uniform=args.allow_uniform,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else "")
            if not args.json:
                print(f"Rendered {len(result['outputs'])} output(s):")
                for output in result["outputs"]:
                    print(f"- {output['path']}")
                print(f"Report: {Path(result['outputs'][0]['path']).parent / 'render-report.json'}")
            return 0
    except StudioError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
