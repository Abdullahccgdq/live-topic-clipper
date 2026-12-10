"""Fast keyframe stream-copy or accurate clip export, optionally replacing audio.

Only short boundary packet windows are probed. A MOV's public companion files are
created by the controller; private fingerprints/timing records allow safe reuse.
"""
from __future__ import annotations

from fractions import Fraction
import math
from pathlib import Path


from common import (ClipError, confined, fingerprint, full_sha256, json_hash,
                    probe_media, read_json, run_command, safe_name, tool_path, write_json)

VIDEO_ENCODER = 'libx264'
VIDEO_CRF = '18'
VIDEO_PRESET = 'fast'
AUDIO_ENCODER = 'aac'
AUDIO_BITRATE = '192k'
MAX_BOUNDARY_SECONDS = 30.0


def _finite(value, label):
    if isinstance(value, bool):
        raise ClipError(f'{label} must be finite seconds')
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ClipError(f'{label} must be finite seconds') from exc
    if not math.isfinite(value):
        raise ClipError(f'{label} must be finite seconds')
    return value


def _stream_duration(stream):
    if stream.get('duration') not in (None, 'N/A'):
        result = _finite(stream['duration'], 'Stream duration')
        return result if result > 0 else None
    try:
        result = float(stream['duration_ts']) * float(Fraction(stream['time_base']))
        return result if math.isfinite(result) and result > 0 else None
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None


def _stream_of_type(info, kind):
    return next((s for s in info.get('streams', [])
                 if isinstance(s, dict) and s.get('codec_type') == kind), None)


def _source_video(info):
    video = _stream_of_type(info, 'video')
    if video is None:
        raise ClipError('Source contains no video stream')
    return video


def source_duration(info):
    if not isinstance(info, dict):
        raise ClipError('Source probe result must be an object')
    video = _stream_of_type(info, 'video')
    if video is not None and _stream_duration(video) is not None:
        return _stream_duration(video)
    spans = [_stream_duration(s) for s in info.get('streams', []) if isinstance(s, dict)]
    spans = [v for v in spans if v is not None]
    if spans:
        return max(spans)
    fmt = info.get('format', {})
    length = _finite(fmt.get('duration'), 'Source duration')
    origin = _finite(fmt.get('start_time', 0), 'Source origin')
    if origin > 0 and length > origin:
        length -= origin
    if length <= 0:
        raise ClipError('Source duration must be positive')
    return length


def _stream_start(stream, fallback=0.0):
    if stream.get('start_time') not in (None, 'N/A'):
        return _finite(stream['start_time'], 'Stream start')
    try:
        return float(stream['start_pts']) * float(Fraction(stream['time_base']))
    except (KeyError, ValueError, TypeError, ZeroDivisionError):
        return fallback


def _video_origin(info):
    return _stream_start(_source_video(info), _finite(info.get('format', {}).get('start_time', 0), 'Container start'))


def _frame_rate(video):
    for name in ('avg_frame_rate', 'r_frame_rate'):
        try:
            value = float(Fraction(str(video.get(name, '0/1'))))
            if math.isfinite(value) and value > 0:
                return value
        except (ValueError, ZeroDivisionError):
            pass
    raise ClipError('Cannot determine source frame rate for duration tolerance')


def _settings(value):
    value = {} if value is None else value
    if not isinstance(value, dict) or set(value) - {'mode', 'preset', 'crf'}:
        raise ClipError('export settings allow mode, preset and crf only')
    result = {'mode': 'copy', 'preset': VIDEO_PRESET, 'crf': 18, **value}
    if result['mode'] not in {'copy', 'accurate'}:
        raise ClipError('Export mode must be copy or accurate')
    if result['preset'] not in {'ultrafast', 'superfast', 'veryfast', 'faster', 'fast', 'medium', 'slow', 'slower', 'veryslow'}:
        raise ClipError('Unknown libx264 preset')
    if isinstance(result['crf'], bool) or not isinstance(result['crf'], (float, int)) or not 0 <= result['crf'] <= 51:
        raise ClipError('CRF must be in 0..51')
    return result


def _packets(path, ffprobe, logs, label, lower, upper, kind='v:0'):
    # read_intervals seeks to an earlier keyframe. The requested interval is
    # bounded, and code below also enforces a maximum usable boundary expansion.
    out, _, _ = run_command([ffprobe, '-v', 'error', '-select_streams', kind,
        '-read_intervals', f'{max(0.0, lower):.9f}%{upper:.9f}',
        '-show_packets', '-show_entries', 'packet=pts_time,dts_time,duration_time,flags',
        '-of', 'json', str(path)], logs, label)
    packets = read_json(out).get('packets')
    if not isinstance(packets, list):
        raise ClipError('Invalid bounded packet probe')
    return [p for p in packets if 'pts_time' in p and 'dts_time' in p]


def _packet_end(packet, frame_seconds):
    return _finite(packet['pts_time'], 'Packet PTS') + _finite(packet.get('duration_time', frame_seconds), 'Packet length')


def _copy_bounds(source, info, start, end, ffprobe, logs, frame_seconds):
    origin, duration = _video_origin(info), source_duration(info)
    head = _packets(source, ffprobe, logs, 'source-head',
                    origin + max(0, start - MAX_BOUNDARY_SECONDS), origin + min(duration, start + frame_seconds))
    keys = [p for p in head if 'K' in p.get('flags', '') and
            start - MAX_BOUNDARY_SECONDS - 1e-6 <= float(p['pts_time']) - origin <= start + 1e-7]
    if not keys:
        raise ClipError('No safe preceding keyframe within 30 seconds; choose export.mode=accurate')
    first = max(keys, key=lambda p: float(p['pts_time']))
    actual_start = max(0.0, float(first['pts_time']) - origin)
    tail = _packets(source, ffprobe, logs, 'source-tail',
                    origin + max(actual_start, end - 2), origin + min(duration + frame_seconds, end + MAX_BOUNDARY_SECONDS))
    next_keys = [p for p in tail if 'K' in p.get('flags', '') and
                 end - 1e-7 <= float(p['pts_time']) - origin <= end + MAX_BOUNDARY_SECONDS + 1e-7]
    if next_keys:
        last = min(next_keys, key=lambda p: float(p['pts_time']))
        actual_end = min(duration, float(last['pts_time']) - origin)
        cutoff = float(last['dts_time']) - origin
    elif duration - end <= MAX_BOUNDARY_SECONDS + 1e-7:
        actual_end = duration
        cutoff = duration + frame_seconds * 4
    else:
        raise ClipError('No safe following keyframe within 30 seconds; choose export.mode=accurate')
    if actual_end <= actual_start or cutoff <= actual_start:
        raise ClipError('No positive stream-copy GOP interval; choose export.mode=accurate')
    return actual_start, actual_end, cutoff - actual_start


def _external_path(external):
    if external is None:
        return None
    if not isinstance(external, dict) or not external.get('path'):
        raise ClipError('external_audio requires an aligned WAV path')
    path = Path(external['path']).expanduser().resolve(strict=True)
    return path, external.get('duration')


def _validated_external(external, ffprobe, logs):
    if external is None:
        return None
    path, declared_duration = external
    try:
        info = probe_media(path, ffprobe, logs)
    except ClipError as exc:
        raise ClipError('External audio must be prepared aligned PCM WAV') from exc
    audio = _stream_of_type(info, 'audio')
    if audio is None or _stream_of_type(info, 'video') is not None:
        raise ClipError('External audio must be prepared aligned PCM WAV')
    format_name = str(info.get('format', {}).get('format_name', '')).split(',')
    codec = str(audio.get('codec_name', ''))
    pcm_codecs = {'pcm_u8', 'pcm_s16le', 'pcm_s24le', 'pcm_s32le',
                  'pcm_s64le', 'pcm_f32le', 'pcm_f64le'}
    if 'wav' not in format_name or codec not in pcm_codecs:
        raise ClipError('External audio must be prepared aligned PCM WAV')
    channels = audio.get('channels')
    try:
        channels = int(channels)
        sample_rate = int(audio.get('sample_rate'))
    except (TypeError, ValueError):
        raise ClipError('External audio must be prepared aligned PCM WAV')
    if channels not in {1, 2} or sample_rate <= 0:
        raise ClipError('External audio must be prepared aligned PCM WAV')
    duration = _stream_duration(audio)
    if duration is None:
        duration = _finite(info.get('format', {}).get('duration'), 'External audio duration')
    if duration <= 0:
        raise ClipError('External audio must be prepared aligned PCM WAV')
    if declared_duration is not None:
        try:
            declared_duration = _finite(declared_duration, 'External audio duration')
        except ClipError:
            declared_duration = None
        if declared_duration is not None and abs(declared_duration - duration) > 0.1:
            raise ClipError('External audio duration does not match its media stream')
    return path, duration


def _copy_metadata(before, after):
    # Copying bitstreams cannot change these facts. Keep the small metadata
    # check because missing HLG tags or a changed pixel format is material.
    a, b = _source_video(before), _source_video(after)
    for field in ('codec_name', 'width', 'height', 'pix_fmt', 'color_space',
                  'color_transfer', 'color_primaries', 'color_range'):
        if a.get(field) not in (None, '', 'unknown', 'unspecified', 'N/A') and str(a[field]) != str(b.get(field)):
            raise ClipError(f'Stream-copy metadata changed: {field}: {a[field]} -> {b.get(field)}')
    def rotation(s):
        for item in s.get('side_data_list', []):
            if 'rotation' in item:
                return float(item['rotation']) % 360
        return float(s.get('tags', {}).get('rotate', 0)) % 360
    if abs((rotation(a) - rotation(b) + 180) % 360 - 180) > .01:
        raise ClipError('Stream-copy rotation changed')


def _timing(info, source_info, actual_start, actual_end, external, tolerance, mode):
    video = _source_video(info)
    audio = _stream_of_type(info, 'audio')
    has_audio = external or _stream_of_type(source_info, 'audio') is not None
    if has_audio != (audio is not None):
        raise ClipError('Exported MOV audio-track presence differs from expected')
    length = source_duration(info)
    if abs(length - (actual_end - actual_start)) > tolerance:
        raise ClipError(f'Exported video duration {length:.6f}s differs from actual source span {actual_end-actual_start:.6f}s')
    video_start = _stream_start(video)
    audio_start = _stream_start(audio, video_start) if audio else None
    if abs(video_start) > max(tolerance, .25):
        raise ClipError(f'Exported video start {video_start:.6f}s is unexpectedly delayed')
    offset = audio_start - video_start if audio_start is not None else None
    if audio is not None:
        source_audio = _stream_of_type(source_info, 'audio')
        expected_offset = 0.0 if external else max(0.0, _stream_start(source_audio, _video_origin(source_info)) - (_video_origin(source_info) + actual_start))
        if abs(offset - expected_offset) > tolerance:
            raise ClipError(f'Exported A/V offset {offset:.6f}s differs from expected {expected_offset:.6f}s')
    if mode == 'copy':
        _copy_metadata(source_info, info)
    return {'duration': length, 'video_start_time': video_start,
            'audio_start_time': audio_start, 'audio_video_offset': offset}


def _cached(cache, signature, output):
    if not isinstance(cache, dict) or cache.get('signature') != signature:
        raise ClipError(f'Private media cache does not match this clip; use a new work_dir: {output}')
    if cache.get('file') != str(output) or not output.is_file():
        raise ClipError(f'Cached MOV missing or path changed: {output}')
    if fingerprint(output) != cache.get('output_fingerprint'):
        raise ClipError(f'Cached MOV fingerprint changed: {output}')
    payload = {key: value for key, value in cache.items() if key != 'record_sha256'}
    if cache.get('record_sha256') != json_hash(payload):
        raise ClipError('Private media timing record changed')
    result = dict(cache['result'])
    result['reused'] = True
    return result


def export_clip(*, source, source_info, clip, ffmpeg, ffprobe, target_dir, work_dir,
                export_settings=None, external_audio=None, source_fingerprint=None,
                tool_fingerprints=None):
    """Export one planned video-relative range. Copy mode expands to GOP edges.

    External audio has already been aligned to video zero by audio.py. Each
    output uses the same *actual* source span for video, audio and subtitles.
    source_start/end remain requested plan values for controller compatibility.
    """
    source = Path(source).expanduser().resolve(strict=True)
    target_dir, work_dir = Path(target_dir).expanduser().resolve(), Path(work_dir).expanduser().resolve()
    if target_dir == work_dir or target_dir.is_relative_to(work_dir) or work_dir.is_relative_to(target_dir):
        raise ClipError('target_dir and private work_dir must be separate, non-nested directories')
    duration = source_duration(source_info)
    rate = _frame_rate(_source_video(source_info))
    tolerance = max(2.0 / rate, .10)
    try:
        start, end = _finite(clip['start'], 'Clip start'), _finite(clip['end'], 'Clip end')
        raw_stem = clip['stem']
    except (KeyError, TypeError) as exc:
        raise ClipError('Clip requires start, end and stem') from exc
    if not isinstance(raw_stem, str) or not raw_stem.strip():
        raise ClipError('Clip stem must be nonempty text')
    if not 0 <= start < end <= duration + 1e-9:
        raise ClipError(f'Clip interval must be inside source-relative duration 0..{duration:.6f}s')
    stem = safe_name(raw_stem)
    settings = _settings(export_settings)
    mode = settings['mode']
    external = _external_path(external_audio)
    tools = {'ffmpeg': tool_path(ffmpeg), 'ffprobe': tool_path(ffprobe)}
    tool_ids = tool_fingerprints or {k: fingerprint(v) for k, v in tools.items()}
    source_fp = source_fingerprint or fingerprint(source)
    external_fp = (external_audio.get('fingerprint') or fingerprint(external[0])) if external else None
    output = confined(target_dir, stem + '.mov').resolve()
    logs, cache_path = confined(work_dir, 'logs'), confined(work_dir, stem + '.media.json')
    identity = {'implementation_sha256': full_sha256(__file__), 'source_fingerprint': source_fp,
                'source_info': source_info, 'clip': clip, 'settings': settings,
                'external_audio_fingerprint': external_fp, 'tools': tool_ids}
    signature = json_hash(identity)
    if cache_path.exists():
        return _cached(read_json(cache_path), signature, output)
    if output.exists():
        raise ClipError(f'Existing MOV has no matching private media cache; refusing to overwrite: {output}')
    external = _validated_external(external, tools['ffprobe'], logs)
    target_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    actual_start, actual_end = start, end
    video_seconds = end - start
    if mode == 'copy':
        actual_start, actual_end, video_seconds = _copy_bounds(source, source_info, start, end, tools['ffprobe'], logs, 1/rate)
    if external and external[1] < actual_end - .002:
        raise ClipError(f'Aligned external audio does not cover actual video end {actual_end:.6f}s')
    # -seek_timestamp makes source seeking independent of a nonzero container
    # origin. Input -t on video uses DTS cutoff for B-frame GOP completion.
    command = [tools['ffmpeg'], '-nostdin', '-hide_banner', '-loglevel', 'error', '-n']
    command += ['-seek_timestamp', '1', '-ss', f'{_video_origin(source_info)+actual_start:.9f}']
    if mode == 'accurate':
        command += ['-accurate_seek']
    command += ['-t', f'{video_seconds:.9f}', '-i', str(source)]
    audio_input = None
    if external:
        command += ['-ss', f'{actual_start:.9f}', '-t', f'{actual_end-actual_start:.9f}', '-i', str(external[0])]
        audio_input = 1
    elif _stream_of_type(source_info, 'audio') is not None:
        if mode == 'copy':
            command += ['-seek_timestamp', '1', '-ss', f'{_video_origin(source_info)+actual_start:.9f}',
                        '-t', f'{actual_end-actual_start:.9f}', '-i', str(source)]
            audio_input = 1
        else:
            audio_input = 0
    command += ['-map', '0:v:0']
    if audio_input is not None:
        command += ['-map', f'{audio_input}:a:0']
    if mode == 'copy':
        command += ['-c:v', 'copy']
    else:
        command += ['-c:v', VIDEO_ENCODER, '-preset', settings['preset'], '-crf', str(settings['crf']), '-fps_mode', 'passthrough']
    if audio_input is not None:
        command += ['-c:a', 'aac', '-b:a', AUDIO_BITRATE] if external or mode == 'accurate' else ['-c:a', 'copy']
    command += ['-map_metadata', '0', '-map_metadata:s:v:0', '0:s:v:0',
                '-avoid_negative_ts', 'make_zero', '-movflags', '+faststart', str(output)]
    stdout, stderr, elapsed = run_command(command, logs, 'export-' + stem)
    if not output.is_file() or output.stat().st_size <= 0:
        raise ClipError('FFmpeg did not create a nonempty MOV')
    info = probe_media(output, tools['ffprobe'], logs)
    timing = _timing(info, source_info, actual_start, actual_end, bool(external), tolerance, mode)
    if mode == 'copy':
        # A bounded presentation-tail sample confirms that container duration is
        # not hiding a late B-frame. No payload hashes or full decode pass.
        output_origin = timing['video_start_time']
        tail = _packets(output, tools['ffprobe'], logs, 'output-tail',
                        output_origin + max(0, timing['duration']-2), output_origin + timing['duration'] + .5)
        if not tail:
            raise ClipError('Stream-copy output has no readable tail packets')
        observed_end = max(_packet_end(p, 1/rate) for p in tail) - output_origin
        if abs(observed_end - (actual_end-actual_start)) > tolerance:
            raise ClipError('Stream-copy presentation tail differs from the selected GOP range')
        actual_end = actual_start + observed_end
        if actual_start > start + 1/rate or actual_end < end - 1/rate:
            raise ClipError('Stream-copy actual boundaries do not cover the requested interval')
    if source_fingerprint is None and fingerprint(source) != source_fp:
        raise ClipError('Source identity changed while exporting; no cache was written')
    if external and external_audio.get('fingerprint') is None and fingerprint(external[0]) != external_fp:
        raise ClipError('External aligned audio changed while exporting')
    output_fp = fingerprint(output)
    result = {'file': str(output), 'source_start': start, 'source_end': end,
              'requested_start': start, 'requested_end': end,
              'actual_source_start': actual_start, 'actual_source_end': actual_end,
              'subtitle_start': actual_start, 'subtitle_end': actual_end,
              'subtitle_output_offset': timing['video_start_time'],
              'subtitle_offset': timing['video_start_time'], **timing,
              'size_bytes': output.stat().st_size, 'mode': mode,
              'reencoded': mode == 'accurate', 'audio_replaced': bool(external),
              'precision_seconds': tolerance, 'output_fingerprint': output_fp,
              'probe_facts': {'video': _source_video(info), 'audio': _stream_of_type(info, 'audio'), 'timing': timing},
              'boundary_deviations': {'start_seconds': actual_start-start, 'end_seconds': actual_end-end},
              'time_note': ('Video copied at GOP boundaries; actual range includes neighboring content.' if mode == 'copy' else 'Video re-encoded; edit points quantized to source frames.'),
              'reused': False}
    cache = {'schema_version': 2, 'signature': signature, 'identity': identity,
             'file': str(output), 'output_fingerprint': output_fp, 'result': result,
             'ffmpeg_stdout': str(stdout), 'ffmpeg_stderr': str(stderr), 'elapsed_seconds': elapsed}
    cache['record_sha256'] = json_hash(cache)
    write_json(cache_path, cache)
    return result
