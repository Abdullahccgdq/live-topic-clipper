"""Accurate re-encoded clip export with private resumable media metadata.

The public delivery directory receives only a MOV. Cache records and subprocess
logs remain in the caller-provided private work directory; failed artifacts are
never removed or overwritten.
"""
from __future__ import annotations

from fractions import Fraction
import math
from pathlib import Path
import shutil

from common import (ClipError, confined, fingerprint, json_hash, probe_media,
                    read_json, run_command, safe_name, tool_path, write_json)

VIDEO_ENCODER = 'libx264'
VIDEO_CRF = '18'
VIDEO_PRESET = 'medium'
AUDIO_ENCODER = 'aac'
AUDIO_BITRATE = '192k'


def _finite(value, label: str) -> float:
    if isinstance(value, bool):
        raise ClipError(f'{label} must be finite seconds')
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ClipError(f'{label} must be finite seconds') from exc
    if not math.isfinite(result):
        raise ClipError(f'{label} must be finite seconds')
    return result


def _stream_duration(stream: dict) -> float | None:
    value = stream.get('duration')
    if value is not None:
        duration = _finite(value, 'Stream duration')
        return duration if duration > 0 else None
    ticks, base = stream.get('duration_ts'), stream.get('time_base')
    if ticks is not None and base is not None:
        try:
            duration = float(ticks) * float(Fraction(str(base)))
        except (TypeError, ValueError, ZeroDivisionError, OverflowError):
            return None
        return duration if math.isfinite(duration) and duration > 0 else None
    return None


def source_duration(info: dict) -> float:
    """Return source-relative video length, never an absolute end timestamp."""
    if not isinstance(info, dict):
        raise ClipError('Source probe result must be an object')
    streams = info.get('streams', [])
    video = next((stream for stream in streams
                  if isinstance(stream, dict) and stream.get('codec_type') == 'video'), None)
    if video is not None:
        video_length = _stream_duration(video)
        if video_length is not None:
            return video_length
    stream_lengths = [_stream_duration(stream) for stream in streams if isinstance(stream, dict)]
    stream_lengths = [value for value in stream_lengths if value is not None]
    if stream_lengths:
        return max(stream_lengths)
    media_format = info.get('format', {})
    value = media_format.get('duration')
    if value is None:
        raise ClipError('Source probe result has no usable video or container duration')
    duration = _finite(value, 'Source duration')
    origin = _finite(media_format.get('start_time', 0), 'Container start time')
    # Some probes report a nonzero-origin container's absolute end PTS in
    # format.duration instead of its playable length. With stream durations
    # missing, remove the origin when duration is clearly beyond that origin.
    if origin > 0 and duration > origin:
        duration -= origin
    if duration <= 0:
        raise ClipError('Source duration must be positive')
    return duration


def _source_video(info: dict) -> dict:
    streams = info.get('streams')
    if not isinstance(streams, list):
        raise ClipError('Source probe result has no streams list')
    video = next((stream for stream in streams
                  if isinstance(stream, dict) and stream.get('codec_type') == 'video'), None)
    if video is None:
        raise ClipError('Source contains no video stream')
    return video


def _has_audio(info: dict) -> bool:
    return any(isinstance(stream, dict) and stream.get('codec_type') == 'audio'
               for stream in info.get('streams', []))


def _frame_rate(video: dict) -> float:
    for field in ('avg_frame_rate', 'r_frame_rate'):
        try:
            rate = float(Fraction(str(video.get(field, '0/1'))))
        except (ValueError, ZeroDivisionError, OverflowError):
            continue
        if math.isfinite(rate) and rate > 0:
            return rate
    raise ClipError('Cannot determine source frame rate for duration tolerance')


def _stream_start(stream: dict, fallback: float = 0.0) -> float:
    value = stream.get('start_time')
    if value is not None:
        return _finite(value, 'Stream start time')
    pts, base = stream.get('start_pts'), stream.get('time_base')
    if pts is not None and base is not None:
        try:
            start = float(pts) * float(Fraction(str(base)))
        except (TypeError, ValueError, ZeroDivisionError, OverflowError):
            return fallback
        return start if math.isfinite(start) else fallback
    return fallback


def _stream_of_type(info: dict, kind: str) -> dict | None:
    return next((stream for stream in info.get('streams', [])
                 if isinstance(stream, dict) and stream.get('codec_type') == kind), None)


def _output_facts(info: dict) -> tuple[float, bool, bool, float, float | None]:
    streams = info.get('streams', [])
    video = _stream_of_type(info, 'video')
    audio = _stream_of_type(info, 'audio')
    if video is None:
        return 0.0, False, audio is not None, 0.0, None
    duration = _stream_duration(video)
    if duration is None:
        duration = source_duration(info)
    format_start = _finite(info.get('format', {}).get('start_time', 0), 'Output container start time')
    video_start = _stream_start(video, format_start)
    audio_start = _stream_start(audio, video_start) if audio is not None else None
    return duration, True, audio is not None, video_start, audio_start


def _expected_audio_video_offset(source_info: dict, clip_start: float) -> float:
    video = _source_video(source_info)
    format_start = _finite(source_info.get('format', {}).get('start_time', 0), 'Source container start time')
    video_start = _stream_start(video, format_start)
    audio = _stream_of_type(source_info, 'audio')
    if audio is None:
        return 0.0
    audio_start = _stream_start(audio, video_start)
    # Audio before the selected video start is trimmed with the clip. Any
    # intentional audio lead-in after the clip start must remain delayed.
    return max(0.0, audio_start - (video_start + clip_start))


def _validate_output(info: dict, source_info: dict, clip_start: float,
                     expected_audio: bool, expected_duration: float,
                     tolerance: float) -> dict:
    actual_duration, has_video, has_audio, video_start, audio_start = _output_facts(info)
    if not has_video:
        raise ClipError('Exported MOV has no video stream')
    if has_audio != expected_audio:
        raise ClipError('Exported MOV audio-track presence differs from source')
    if abs(actual_duration - expected_duration) > tolerance:
        raise ClipError(
            f'Exported MOV video duration {actual_duration:.6f}s differs from requested '
            f'{expected_duration:.6f}s by more than {tolerance:.6f}s')
    if abs(video_start) > tolerance:
        raise ClipError(f'Exported MOV video stream starts at {video_start:.6f}s, outside zero-start tolerance {tolerance:.6f}s')
    audio_video_offset = None
    if has_audio and audio_start is not None:
        audio_video_offset = audio_start - video_start
        expected_offset = _expected_audio_video_offset(source_info, clip_start)
        if abs(audio_video_offset - expected_offset) > tolerance:
            raise ClipError(
                f'Exported audio/video start offset {audio_video_offset:.6f}s differs from '
                f'source-relative offset {expected_offset:.6f}s by more than {tolerance:.6f}s')
    return {'duration': actual_duration, 'video_start_time': video_start,
            'audio_start_time': audio_start, 'audio_video_offset': audio_video_offset}


def _tool_identity(value: str) -> tuple[str, dict]:
    resolved = tool_path(value)
    return resolved, fingerprint(resolved)


def _cache_path(work_dir: Path, stem: str) -> Path:
    return confined(work_dir, safe_name(stem) + '.media.json')


def _result_from_cache(cache: dict, expected_signature: str, output: Path,
                       source_info: dict, source_start: float, source_end: float,
                       expected_audio: bool, tolerance: float, ffprobe: str,
                       log_dir: Path) -> dict:
    if not isinstance(cache, dict) or cache.get('signature') != expected_signature:
        raise ClipError(f'Private media cache does not match this clip; use a new work_dir: {output}')
    if cache.get('file') != str(output) or not output.is_file():
        raise ClipError(f'Cached MOV is missing or points to a different path; preserve artifacts and use a new work_dir: {output}')
    expected_fp = cache.get('output_fingerprint')
    current_fp = fingerprint(output)
    if current_fp != expected_fp:
        raise ClipError(f'Cached MOV fingerprint changed; preserve artifacts and use a new work_dir: {output}')
    info = probe_media(output, ffprobe, log_dir)
    timing = _validate_output(info, source_info, source_start, expected_audio,
                              source_end - source_start, tolerance)
    return {
        'file': str(output),
        'source_start': source_start,
        'source_end': source_end,
        'duration': timing['duration'],
        'video_start_time': timing['video_start_time'],
        'audio_start_time': timing['audio_start_time'],
        'audio_video_offset': timing['audio_video_offset'],
        'size_bytes': output.stat().st_size,
        'reencoded': True,
        'precision_seconds': tolerance,
        'time_note': cache.get('time_note', ''),
        'reused': True,
    }


def export_clip(*, source: Path, source_info: dict, clip: dict, ffmpeg: str,
                ffprobe: str, target_dir: Path, work_dir: Path) -> dict:
    """Re-encode one planned clip at requested source-relative start/end times.

    ``source_start``/``source_end`` in the result are the requested source
    times. Video cuts are quantized to source frame boundaries; audio is cut at
    the nearest decoded sample and AAC packet. The measured output duration is
    returned separately rather than claiming an impossible exact media boundary.
    """
    source = Path(source).expanduser().resolve(strict=True)
    target_dir = Path(target_dir).expanduser().resolve()
    work_dir = Path(work_dir).expanduser().resolve()
    if target_dir == work_dir or target_dir.is_relative_to(work_dir) or work_dir.is_relative_to(target_dir):
        raise ClipError('target_dir and private work_dir must be separate, non-nested directories')
    if not source.is_file():
        raise ClipError(f'Regular source media file required: {source}')
    duration = source_duration(source_info)
    video = _source_video(source_info)
    frame_rate = _frame_rate(video)
    tolerance = max(2.0 / frame_rate, 0.10)
    try:
        start = _finite(clip['start'], 'Clip start')
        end = _finite(clip['end'], 'Clip end')
        stem_value = clip['stem']
    except (KeyError, TypeError) as exc:
        raise ClipError(f'Clip requires start, end and stem: {exc}') from exc
    if not isinstance(stem_value, str) or not stem_value.strip():
        raise ClipError('Clip stem must be nonempty text')
    stem = safe_name(stem_value)
    if not stem or stem in {'.', '..'}:
        raise ClipError('Clip stem must produce a safe filename')
    if not 0 <= start < end <= duration + 1e-9:
        raise ClipError(f'Clip interval must be inside source-relative duration 0..{duration:.6f}s')
    expected_duration = end - start
    expected_audio = _has_audio(source_info)
    ffmpeg_path, ffmpeg_fp = _tool_identity(ffmpeg)
    ffprobe_path, ffprobe_fp = _tool_identity(ffprobe)
    source_fp = fingerprint(source)
    output = confined(target_dir, stem + '.mov').resolve()
    if output.parent != target_dir:
        raise ClipError('Clip output path escaped target directory')
    log_dir = confined(work_dir, 'logs')
    cache_path = _cache_path(work_dir, stem)
    identity = {
        'source_fingerprint': source_fp,
        'source_info': source_info,
        'clip': clip,
        'ffmpeg': ffmpeg_fp,
        'ffprobe': ffprobe_fp,
        'settings': {'video_encoder': VIDEO_ENCODER, 'crf': VIDEO_CRF,
                     'preset': VIDEO_PRESET, 'audio_encoder': AUDIO_ENCODER,
                     'audio_bitrate': AUDIO_BITRATE, 'seek_mode': 'accurate-reencode',
                     'source_relative_times': True},
    }
    signature = json_hash(identity)

    if cache_path.exists():
        cache = read_json(cache_path)
        return _result_from_cache(cache, signature, output, source_info,
                                  start, end, expected_audio, tolerance,
                                  ffprobe_path, log_dir)
    if output.exists():
        raise ClipError(f'Existing MOV has no matching private media cache; refusing to overwrite: {output}')

    target_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    # Input-side -ss is relative to the media start and, with transcoding, FFmpeg
    # accurately decodes/discards to the requested point rather than copying a
    # preceding keyframe. Do not reset each stream independently: its source
    # relative audio/video start offset must survive. make_zero applies one
    # mux-wide DTS shift; the measured video start is returned for subtitle timing.
    command = [ffmpeg_path, '-nostdin', '-hide_banner', '-loglevel', 'error', '-n',
               '-accurate_seek', '-ss', f'{start:.9f}', '-i', str(source),
               '-t', f'{expected_duration:.9f}', '-map', '0:v:0']
    if expected_audio:
        command += ['-map', '0:a:0']
    command += ['-c:v', VIDEO_ENCODER, '-preset', VIDEO_PRESET,
                '-crf', VIDEO_CRF, '-fps_mode', 'passthrough']
    if expected_audio:
        command += ['-c:a', AUDIO_ENCODER, '-b:a', AUDIO_BITRATE]
    command += ['-map_metadata', '-1', '-avoid_negative_ts', 'make_zero',
                '-movflags', '+faststart', str(output)]
    stdout_path, stderr_path, elapsed = run_command(command, log_dir, 'export-' + stem)
    if not output.is_file() or output.stat().st_size <= 0:
        raise ClipError(f'FFmpeg produced no nonempty MOV: {output}; logs: {stdout_path}; {stderr_path}')
    output_info = probe_media(output, ffprobe_path, log_dir)
    timing = _validate_output(output_info, source_info, start, expected_audio,
                              expected_duration, tolerance)
    measured_duration = timing['duration']
    if fingerprint(source) != source_fp:
        raise ClipError('Source identity changed while exporting; no private reuse cache was written')
    output_fp = fingerprint(output)
    time_note = (
        f'Requested source-relative interval {start:.6f}–{end:.6f}s. '
        f'Measured output video duration {measured_duration:.6f}s and video start '
        f'{timing["video_start_time"]:.6f}s; source A/V start offset preserved as '
        f'{timing["audio_video_offset"] if timing["audio_video_offset"] is not None else "no audio"}. '
        f'Video edit points quantize to source frames (rate about {frame_rate:.6g} fps); '
        f'audio is decoded to samples and re-encoded as AAC. Accepted duration/start '
        f'deviation is at most {tolerance:.6f}s.'
    )
    cache = {
        'schema_version': 1,
        'signature': signature,
        'identity': identity,
        'file': str(output),
        'source_start': start,
        'source_end': end,
        'duration': measured_duration,
        'video_start_time': timing['video_start_time'],
        'audio_start_time': timing['audio_start_time'],
        'audio_video_offset': timing['audio_video_offset'],
        'size_bytes': output.stat().st_size,
        'output_fingerprint': output_fp,
        'reencoded': True,
        'precision_seconds': tolerance,
        'time_note': time_note,
        'ffmpeg_stdout': str(stdout_path),
        'ffmpeg_stderr': str(stderr_path),
        'elapsed_seconds': elapsed,
    }
    write_json(cache_path, cache)
    return {
        'file': str(output),
        'source_start': start,
        'source_end': end,
        'duration': measured_duration,
        'video_start_time': timing['video_start_time'],
        'audio_start_time': timing['audio_start_time'],
        'audio_video_offset': timing['audio_video_offset'],
        'size_bytes': output.stat().st_size,
        'reencoded': True,
        'precision_seconds': tolerance,
        'time_note': time_note,
        'reused': False,
    }
