"""Verified stream-copy MOV export; every subprocess writes regular-file logs.

These checks establish bounded decoding and sampled packet correspondence. They
do not claim complete packet hashing, full listening, or frame-accurate recoding.
"""
from __future__ import annotations

from fractions import Fraction
import math
import os
from pathlib import Path
import shutil

from common import (ClipError, fingerprint, json_hash, probe_media, read_json,
                    run_command, safe_name, write_json)

SCHEMA_VERSION = 1
IMPLEMENTATION = "live-topic-clipper-media-v2"
DEFAULTS = {"head_margin_seconds": 0.7, "tail_margin_seconds": 0.7,
            "keyframe_lookback_seconds": 10.0, "max_start_pre_roll_seconds": 12.0,
            "decode_seconds": 0.6}


def _number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ClipError(f"{label} must be finite numeric data")
    try:
        result = float(value)
    except (ValueError, TypeError) as exc:
        raise ClipError(f"{label} must be finite numeric data") from exc
    if not math.isfinite(result):
        raise ClipError(f"{label} must be finite numeric data")
    return result


def _first_stream(info: dict, kind: str, required: bool = False) -> dict | None:
    streams = info.get("streams", [])
    stream = next((s for s in streams if s.get("codec_type") == kind), None)
    if required and stream is None:
        raise ClipError(f"A {kind} stream is required")
    return stream


def _frame_seconds(stream: dict) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            rate = float(Fraction(str(stream.get(key, "0/1"))))
            if math.isfinite(rate) and rate > 0:
                return 1.0 / rate
        except (ValueError, ZeroDivisionError, OverflowError):
            pass
    raise ClipError("Cannot determine a frame-sized timing tolerance from source video rate")


def _rotation(stream: dict) -> float | None:
    for item in stream.get("side_data_list", []):
        if "rotation" in item:
            return _number(item["rotation"], "rotation") % 360
    for key, value in stream.get("tags", {}).items():
        if key.lower() == "rotate":
            return _number(value, "rotation") % 360
    return None


def _duration(info: dict) -> float:
    value = _number(info.get("format", {}).get("duration"), "media duration")
    if value <= 0:
        raise ClipError("Media duration must be positive")
    return value


def _origin(info: dict) -> float:
    value = info.get("format", {}).get("start_time")
    if value is None:
        value = (_first_stream(info, "video", True) or {}).get("start_time", 0)
    return _number(value, "media start time")


def _effective_settings(settings: dict) -> dict:
    result = {key: _number(settings.get(key, default), key) for key, default in DEFAULTS.items()}
    for key, value in result.items():
        if value < 0 or (key in {"keyframe_lookback_seconds", "max_start_pre_roll_seconds", "decode_seconds"} and value == 0):
            raise ClipError(f"Invalid positive/nonnegative export setting: {key}")
    return result


def _normalize_exclusions(exclusions: list, duration: float) -> list[dict]:
    if not isinstance(exclusions, list):
        raise ClipError("Exclusions must be a list")
    result = []
    for index, exclusion in enumerate(exclusions):
        if not isinstance(exclusion, dict):
            raise ClipError(f"Invalid exclusion {index}")
        start = _number(exclusion.get("start"), "exclusion start")
        end = _number(exclusion.get("end"), "exclusion end")
        if start < 0 or start >= end or end > duration + 1e-6:
            raise ClipError(f"Exclusion is outside the source timeline: {exclusion}")
        result.append({"start": start, "end": end, "reason": str(exclusion.get("reason", ""))})
    return sorted(result, key=lambda x: (x["start"], x["end"], x["reason"]))


def _intersects(start: float, end: float, exclusions: list[dict]) -> bool:
    return any(max(start, ex["start"]) < min(end, ex["end"]) - 1e-9 for ex in exclusions)


def _padding(start: float, end: float, duration: float, exclusions: list[dict],
             settings: dict, tolerance: float) -> tuple[float, float, float]:
    if _intersects(start, end, exclusions):
        raise ClipError("Clip core intersects an exclusion; revise/hold the review item")
    desired_start = max(0.0, start - settings["head_margin_seconds"])
    desired_end = min(duration, end + settings["tail_margin_seconds"])
    safe_lower = 0.0
    for exclusion in exclusions:
        if exclusion["end"] <= start:
            # Leave two frames for stream timestamp reordering and audio packet padding.
            bound = exclusion["end"] + tolerance * 2
            safe_lower = max(safe_lower, bound)
            desired_start = max(desired_start, bound)
        elif exclusion["start"] >= end:
            desired_end = min(desired_end, exclusion["start"] - tolerance * 2)
    if desired_start > start or desired_end < end:
        raise ClipError("No safe frame-sized padding around excluded content; hold this boundary for review")
    return desired_start, desired_end, safe_lower


def _validate_metadata(source: dict, output: dict) -> dict:
    before = _first_stream(source, "video", True)
    after = _first_stream(output, "video", True)
    checked = {}
    unspecified = {None, "", "unknown", "unspecified", "N/A"}
    for key in ("codec_name", "width", "height", "pix_fmt", "field_order", "color_range",
                "color_space", "color_transfer", "color_primaries", "chroma_location", "sample_aspect_ratio"):
        expected = before.get(key)
        if expected not in unspecified and expected != "0:1":
            actual = after.get(key)
            if str(actual) != str(expected):
                raise ClipError(f"Video metadata changed: {key}: {expected!r} -> {actual!r}")
            checked[key] = expected
    rotation_before, rotation_after = _rotation(before), _rotation(after)
    # Missing rotation and an explicit zero both describe an unrotated frame.
    if abs(((rotation_before or 0) - (rotation_after or 0) + 180) % 360 - 180) > 0.01:
        raise ClipError(f"Video rotation changed: {rotation_before} -> {rotation_after}")
    checked["rotation"] = rotation_before
    audio_before, audio_after = _first_stream(source, "audio"), _first_stream(output, "audio")
    if bool(audio_before) != bool(audio_after):
        raise ClipError("Audio presence changed during stream copy")
    audio_fields = {}
    if audio_before:
        for key in ("codec_name", "sample_fmt", "sample_rate", "channels", "channel_layout", "bits_per_sample"):
            expected = audio_before.get(key)
            if expected not in unspecified:
                actual = audio_after.get(key)
                if str(actual) != str(expected):
                    raise ClipError(f"Audio metadata changed: {key}: {expected!r} -> {actual!r}")
                audio_fields[key] = expected
    return {"video": checked, "audio": audio_fields if audio_before else None}


def _tool_identity(tool: str) -> dict:
    resolved = shutil.which(str(tool)) or str(tool)
    path = Path(resolved).expanduser().resolve()
    if not path.is_file():
        raise ClipError(f"Existing media tool is required: {tool}")
    return fingerprint(path)


def _packets(path: Path, ffprobe: str, log_dir: Path, label: str,
             lower_absolute: float, upper_absolute: float) -> list[dict]:
    stdout, _, _ = run_command([
        str(ffprobe), "-v", "error", "-select_streams", "v:0", "-read_intervals",
        f"{lower_absolute:.9f}%{upper_absolute:.9f}", "-show_packets", "-show_data_hash", "sha256",
        "-show_entries", "packet=pts_time,dts_time,duration_time,flags,data_hash", "-of", "json", str(path)
    ], log_dir, label)
    data = read_json(stdout)
    if not isinstance(data, dict) or not isinstance(data.get("packets"), list):
        raise ClipError(f"ffprobe returned invalid video packets: {stdout}")
    return data["packets"]


def _choose_keyframe(source: Path, source_info: dict, ffprobe: str, log_dir: Path,
                     label: str, desired_start: float, core_start: float, safe_lower: float,
                     settings: dict, tolerance: float) -> tuple[float, list[dict]]:
    origin = _origin(source_info)
    maximum = min(settings["keyframe_lookback_seconds"], settings["max_start_pre_roll_seconds"])
    lookback = min(2.0, maximum)
    while True:
        lower = max(0.0, desired_start - lookback, core_start - settings["max_start_pre_roll_seconds"])
        upper = min(_duration(source_info), core_start + tolerance)
        packets = _packets(source, ffprobe, log_dir, label + ".source-packets", origin + lower, origin + upper)
        candidates = []
        for packet in packets:
            if "K" not in packet.get("flags", "") or "pts_time" not in packet or not packet.get("data_hash"):
                continue
            pts = _number(packet["pts_time"], "keyframe PTS") - origin
            dts = _number(packet.get("dts_time", packet["pts_time"]), "keyframe DTS") - origin
            if (pts <= core_start + 1e-9 and pts >= lower - 1e-6 and
                    pts >= core_start - settings["max_start_pre_roll_seconds"] - 1e-6 and
                    (safe_lower <= 0 or min(pts, dts) >= safe_lower)):
                candidates.append((pts, packet))
        if candidates:
            preceding = [p for p in candidates if p[0] <= desired_start]
            # If an exclusion forces less head padding, a keyframe before the core
            # remains safe even when it falls after the original padded start.
            chosen = max(preceding, key=lambda p: p[0]) if preceding else min(candidates, key=lambda p: p[0])
            return max(0.0, chosen[0]), packets
        if lookback >= maximum:
            raise ClipError(f"No safe preceding keyframe within configured lookback/pre-roll bounds for {label}; hold or revise the boundary")
        lookback = min(maximum, lookback * 2)


def _video_cutoff(source: Path, source_info: dict, ffprobe: str, log_dir: Path,
                  label: str, seek: float, core_end: float, desired_end: float,
                  tolerance: float) -> tuple[float, dict]:
    """Stop the decode-order prefix before a frame presents beyond the target.

    ffmpeg stream-copy -t limits decode timestamps, not presentation ends. A
    reference frame can therefore carry later content past a nominal -t, while
    simply reducing the shared -t also truncates otherwise valid AAC audio.
    """
    origin = _origin(source_info)
    window = max(2.0, tolerance * 8)
    packets = _packets(source, ffprobe, log_dir, label + ".source-tail",
                       origin + max(seek, desired_end - window),
                       origin + min(_duration(source_info) + tolerance, desired_end + window))
    if not packets:
        raise ClipError("No bounded source tail packet evidence for stream-copy cutoff")
    cutoff, kept_end = None, None
    for packet in packets:
        pts = _number(packet.get("pts_time"), "source tail PTS") - origin
        dts = _number(packet.get("dts_time", packet.get("pts_time")), "source tail DTS") - origin
        length = _number(packet.get("duration_time"), "source video packet duration")
        if length <= 0:
            raise ClipError("Source tail packet duration must be positive")
        if pts + length > desired_end + 1e-6:
            cutoff = dts
            break
        kept_end = max(kept_end if kept_end is not None else pts, pts + length)
    if kept_end is None or kept_end < core_end - tolerance:
        raise ClipError("No safe decode-order tail prefix covers the reviewed core; revise/hold the boundary")
    # No over-bound packet means the bounded probe reached the physical tail.
    cutoff = desired_end if cutoff is None else min(desired_end, cutoff)
    if cutoff <= seek:
        raise ClipError("No positive safe stream-copy video interval")
    return cutoff - seek, {"source_video_decode_cutoff": cutoff,
                           "sampled_video_presentation_end": kept_end,
                           "desired_source_end": desired_end,
                           "source_tail_packets_sampled": len(packets)}


def _av_packets(path: Path, ffprobe: str, log_dir: Path, label: str,
                lower: float, upper: float) -> list[dict]:
    stdout, _, _ = run_command([
        str(ffprobe), "-v", "error", "-read_intervals", f"{lower:.9f}%{upper:.9f}",
        "-show_packets", "-show_entries", "packet=stream_index,pts_time,dts_time,duration_time",
        "-of", "json", str(path)
    ], log_dir, label)
    data = read_json(stdout)
    if not isinstance(data, dict) or not isinstance(data.get("packets"), list):
        raise ClipError(f"ffprobe returned invalid audio/video packet bounds: {stdout}")
    return data["packets"]


def _presentation_bounds(output: Path, info: dict, ffprobe: str, log_dir: Path,
                         label: str, offset: float, tolerance: float) -> dict:
    """Use real first/tail PTS, since container duration can understate B-frame ends."""
    origin, duration = _origin(info), _duration(info)
    window = max(2.0, tolerance * 8)
    head = _av_packets(output, ffprobe, log_dir, label + ".av-head", origin,
                       origin + min(duration, window))
    tail = _av_packets(output, ffprobe, log_dir, label + ".av-tail",
                       origin + max(0.0, duration - window), origin + duration + window)
    bounds = []
    for stream in info.get("streams", []):
        if stream.get("codec_type") not in {"video", "audio"}:
            continue
        first = [p for p in head if p.get("stream_index") == stream.get("index")]
        last = [p for p in tail if p.get("stream_index") == stream.get("index")]
        if not first or not last:
            raise ClipError("Missing bounded head/tail packet evidence for an output stream")
        lower = min(_number(p.get("pts_time"), "output head PTS") for p in first)
        upper = max(_number(p.get("pts_time"), "output tail PTS") +
                    _number(p.get("duration_time"), "output packet duration") for p in last)
        bounds.append({"stream_index": stream["index"], "codec_type": stream["codec_type"],
                       "source_start": lower + offset, "source_end": upper + offset,
                       "head_packets_sampled": len(first), "tail_packets_sampled": len(last)})
    return {"source_start": min(b["source_start"] for b in bounds),
            "source_end": max(b["source_end"] for b in bounds), "streams": bounds}


def _check_receipt(receipt: dict, signature: str, output: Path) -> dict:
    if (not isinstance(receipt, dict) or receipt.get("schema_version") != SCHEMA_VERSION or
            receipt.get("completed") is not True or receipt.get("input_signature") != signature):
        raise ClipError(f"Existing export receipt is incomplete or belongs to different inputs: {output}")
    payload = {key: value for key, value in receipt.items() if key != "receipt_payload_sha256"}
    if receipt.get("receipt_payload_sha256") != json_hash(payload):
        raise ClipError(f"Existing export receipt failed its payload checksum: {output}")
    if not output.is_file() or receipt.get("file") != str(output):
        raise ClipError(f"Completed receipt output is missing/mismatched: {output}")
    current = fingerprint(output)
    if current != receipt.get("output_fingerprint"):
        raise ClipError(f"Existing output no longer matches its completed receipt: {output}")
    required = ("copy_source_start", "copy_source_end", "subtitle_offset", "output_duration", "size_bytes", "verification")
    if any(key not in receipt for key in required):
        raise ClipError(f"Completed receipt lacks required validation fields: {output}")
    return receipt


def export_clip(*, source: Path, source_info: dict, clip: dict, exclusions: list,
                settings: dict, ffmpeg: str, ffprobe: str, target_dir: Path, log_dir: Path) -> dict:
    """Export one reviewed ready/partial clip, or reuse only its verified receipt."""
    source = Path(source).expanduser().resolve()
    target_dir, log_dir = Path(target_dir).resolve(), Path(log_dir).resolve()
    duration = _duration(source_info)
    video = _first_stream(source_info, "video", True)
    tolerance = max(0.002, _frame_seconds(video) * 2)
    effective = _effective_settings(settings)
    if clip.get("status") not in {"ready", "partial"}:
        raise ClipError("Only ready or explicitly partial items may be exported")
    for key in ("clip_id", "topic_id", "title"):
        if not isinstance(clip.get(key), str) or not clip[key].strip():
            raise ClipError(f"Clip requires nonempty {key}")
    start, end = _number(clip.get("start"), "clip start"), _number(clip.get("end"), "clip end")
    if start < 0 or start >= end or end > duration + 1e-6:
        raise ClipError("Clip core must lie within original video-relative timeline")
    exclusions = _normalize_exclusions(exclusions, duration)
    desired_start, desired_end, safe_lower = _padding(start, end, duration, exclusions, effective, tolerance)
    stem = safe_name(clip["clip_id"] + "_" + clip["title"])
    if not stem or stem in {".", ".."}:
        raise ClipError("Unsafe clip output name")
    output = target_dir / (stem + ".mov")
    receipt_path = target_dir / (stem + ".receipt.json")
    if output.parent.resolve() != target_dir or receipt_path.parent.resolve() != target_dir:
        raise ClipError("Output filename escapes target directory")
    identity = {"implementation": IMPLEMENTATION, "source": fingerprint(source),
                "source_info": source_info, "clip": clip, "exclusions": exclusions,
                "settings": effective, "ffmpeg": _tool_identity(ffmpeg), "ffprobe": _tool_identity(ffprobe)}
    signature = json_hash(identity)
    if receipt_path.exists():
        return _check_receipt(read_json(receipt_path), signature, output)
    if output.exists():
        raise ClipError(f"Existing MOV has no completed matching receipt; use a new run/output directory: {output}")
    target_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    seek, source_packets = _choose_keyframe(source, source_info, ffprobe, log_dir, stem,
                                           desired_start, start, safe_lower, effective, tolerance)
    video_seconds, cutoff_evidence = _video_cutoff(source, source_info, ffprobe, log_dir,
                                                  stem, seek, end, desired_end, tolerance)
    # ffmpeg input -ss is relative to input start; ffprobe packet timestamps retain
    # the container origin. Input durations separate video DTS from audio PTS cuts.
    command = [str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "warning", "-n",
               "-ss", f"{seek:.9f}", "-t", f"{video_seconds:.9f}", "-i", str(source)]
    if _first_stream(source_info, "audio"):
        command += ["-ss", f"{seek:.9f}", "-t", f"{desired_end - seek:.9f}", "-i", str(source),
                    "-map", "0:v:0", "-map", "1:a:0"]
    else:
        command += ["-map", "0:v:0"]
    command += ["-c", "copy", "-map_metadata", "0", "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart", str(output)]
    export_stdout, export_stderr, elapsed = run_command(command, log_dir, stem + ".export")
    if not output.is_file() or output.stat().st_size <= 0:
        raise ClipError(f"ffmpeg produced no MOV: {output}")
    output_info = probe_media(output, ffprobe, log_dir)
    metadata = _validate_metadata(source_info, output_info)
    output_duration = _duration(output_info)
    output_origin = _origin(output_info)
    head = _packets(output, ffprobe, log_dir, stem + ".output-head", output_origin,
                    output_origin + min(output_duration, max(1.0, tolerance * 4)))
    if not head or "K" not in head[0].get("flags", "") or not head[0].get("data_hash"):
        raise ClipError(f"Output does not start with a hashed video keyframe: {output}")
    first = head[0]
    first_output_pts = _number(first.get("pts_time"), "output first video PTS")
    matches = [p for p in source_packets if p.get("data_hash") == first["data_hash"] and "pts_time" in p]
    if not matches:
        raise ClipError(f"Output first keyframe did not match the bounded source packet sample: {output}")
    origin = _origin(source_info)
    match = min(matches, key=lambda p: abs(_number(p["pts_time"], "source first video PTS") - origin - seek))
    first_source_pts = _number(match["pts_time"], "source first video PTS") - origin
    if abs(first_source_pts - seek) > tolerance:
        raise ClipError("Copied first keyframe differs from selected source keyframe")
    offset = first_source_pts - first_output_pts
    packet_bounds = _presentation_bounds(output, output_info, ffprobe, log_dir, stem, offset, tolerance)
    actual_start, raw_end = packet_bounds["source_start"], packet_bounds["source_end"]
    if actual_start < -tolerance or raw_end > duration + tolerance:
        raise ClipError("Copied media interval exceeds source timeline beyond frame-sized tolerance")
    actual_start, actual_end = max(0.0, actual_start), min(duration, raw_end)
    if any(bounds["source_start"] > start + tolerance or bounds["source_end"] < end - tolerance
           for bounds in packet_bounds["streams"]):
        raise ClipError("An output stream does not cover the reviewed clip core")
    if start - actual_start > effective["max_start_pre_roll_seconds"] + tolerance:
        raise ClipError("Copied keyframe pre-roll exceeds configured maximum")
    if abs(actual_end - desired_end) > tolerance:
        raise ClipError(f"Output end differs from requested end by more than {tolerance:.6f}s")
    if _intersects(actual_start, actual_end, exclusions):
        raise ClipError("Actual copied interval intersects excluded content; MOV is untrusted and has no completed receipt")
    checks = []
    check_duration = min(effective["decode_seconds"], output_duration)
    for label, position in (("head", 0.0), ("tail", max(0.0, output_duration - check_duration))):
        decode_command = [str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error"]
        if position:
            decode_command += ["-ss", f"{position:.9f}"]
        decode_command += ["-i", str(output), "-t", f"{check_duration:.9f}", "-map", "0:v:0"]
        if _first_stream(source_info, "audio"):
            decode_command += ["-map", "0:a:0"]
        decode_command += ["-f", "null", os.devnull]
        stdout, stderr, seconds = run_command(decode_command, log_dir, stem + ".decode-" + label)
        if Path(stderr).stat().st_size:
            raise ClipError(f"Nonempty ffmpeg error log in {label} decode check: {stderr}")
        checks.append({"part": label, "start": position, "duration": check_duration,
                       "stderr": str(stderr), "elapsed_seconds": seconds, "passed": True})
    # Recheck the sampled source identity before publishing a completed receipt.
    if fingerprint(source) != identity["source"]:
        raise ClipError("Source changed while exporting; completed receipt will not be written")
    result = dict(clip, schema_version=SCHEMA_VERSION, completed=True, input_signature=signature,
        file=str(output), receipt=str(receipt_path), copy_source_start=actual_start,
        copy_source_end=actual_end, subtitle_offset=offset, output_duration=output_duration,
        size_bytes=output.stat().st_size, output_fingerprint=fingerprint(output),
        first_video_source_pts=first_source_pts, first_video_output_pts=first_output_pts,
        first_video_packet_sha256=first["data_hash"], source_packet_match=True,
        metadata_preservation=metadata, decode_checks=checks,
        source_tail_cutoff=cutoff_evidence, packet_presentation_bounds=packet_bounds,
        verification="metadata_per_stream_core_bounded_packet_bounds_first_keyframe_sha256_head_tail_decode",
        verification_limits="Only first packet correspondence and bounded edge decoding; sampled file identity is not a full-content checksum or full listening.",
        export_command=command, export_stdout=str(export_stdout), export_stderr=str(export_stderr),
        export_elapsed_seconds=elapsed, source_fingerprint=identity["source"])
    result["receipt_payload_sha256"] = json_hash(result)
    write_json(receipt_path, result)
    return result
