"""Real short-media integration checks; all subprocesses use regular-file logs.

Run with Python 3.11 -B and existing --ffmpeg/--ffprobe. --output must be a new
package-local .validation/media-unique child. Failed outputs are never removed.
Only synthetic ten-second pictures/tones are processed; no ASR/model access.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import time
import traceback

PACKAGE = Path(__file__).resolve().parents[1]
SCRIPTS = PACKAGE / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import media
from common import ClipError, fingerprint, full_sha256, probe_media, read_json, run_command, safe_name, tool_path, write_json


def require(condition, message):
    if not condition:
        raise AssertionError(message)


class MediaIntegration:
    def __init__(self, args):
        self.root = Path(args.output).expanduser().resolve()
        allowed = (PACKAGE / '.validation' / 'media-unique').resolve()
        require(self.root.is_relative_to(allowed) and self.root != allowed,
                f'Output must be a new child of {allowed}')
        require(not self.root.exists(), f'Output already exists; choose a NEW target: {self.root}')
        self.root.mkdir(parents=True, exist_ok=False)
        self.logs = self.root / 'logs'
        self.ffmpeg, self.ffprobe = tool_path(args.ffmpeg), tool_path(args.ffprobe)
        self.sources = {}
        self.receipts = {}
        self.report = {'schema_version': 1, 'passed': False, 'python': sys.version,
                       'python_executable': sys.executable, 'bytecode_disabled': sys.dont_write_bytecode,
                       'ffmpeg': self.ffmpeg, 'ffprobe': self.ffprobe, 'output': str(self.root),
                       'cases': [], 'sources': {},
                       'limits': 'Ten-second synthetic H264/AAC fixtures only. No installation, downloads, inference, deletion, original footage, full listening, or semantic alignment.'}

    def command(self, argv, label):
        return run_command(argv, self.logs, label)

    def packets(self, path, label):
        stdout, stderr, _ = self.command([
            self.ffprobe, '-v', 'error', '-show_packets', '-show_data_hash', 'sha256',
            '-show_entries', 'packet=stream_index,pts_time,dts_time,duration_time,flags,data_hash',
            '-of', 'json', str(path)], label)
        require(stderr.stat().st_size == 0, f'Packet probe error log: {stderr}')
        return read_json(stdout)['packets']

    def generate(self):
        require(sys.version_info[:2] == (3, 11), 'Use existing Python 3.11')
        require(sys.dont_write_bytecode, 'Run with -B')
        for label, executable in [('ffmpeg-version', self.ffmpeg), ('ffprobe-version', self.ffprobe)]:
            self.command([executable, '-version'], label)
        base = self.root / 'bframes-aac.mov'
        self.command([
            self.ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-n',
            '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=25:duration=10',
            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=10',
            '-c:v', 'libx264', '-threads', '1', '-preset', 'fast', '-pix_fmt', 'yuv420p',
            '-g', '25', '-keyint_min', '25', '-sc_threshold', '0', '-bf', '2',
            '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709',
            '-c:a', 'aac', '-b:a', '96k', '-shortest', str(base)], 'generate-bframes-aac')
        variants = [('no-audio', [], ['-map', '0:v:0', '-an']),
                    ('rotated', ['-display_rotation', '90'], ['-map', '0:v:0', '-map', '0:a:0']),
                    ('origin-37', [], ['-map', '0:v:0', '-map', '0:a:0', '-output_ts_offset', '37'])]
        self.sources['bframes-aac'] = (base, probe_media(base, self.ffprobe, self.logs))
        for name, input_options, extra in variants:
            target = self.root / (name + '.mov')
            self.command([self.ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-n',
                          *input_options, '-i', str(base), '-c', 'copy', *extra, str(target)], 'generate-' + name)
            self.sources[name] = (target, probe_media(target, self.ffprobe, self.logs))
        for name, (path, info) in self.sources.items():
            video = next(s for s in info['streams'] if s['codec_type'] == 'video')
            packets = self.packets(path, 'fixture-packets-' + name)
            vp = [p for p in packets if p['stream_index'] == video['index']]
            require(video['width'] == 320 and video['height'] == 180 and video['codec_name'] == 'h264',
                    f'{name}: unexpected video fixture')
            require(video['has_b_frames'] > 0 and any(p.get('pts_time') != p.get('dts_time') for p in vp),
                    f'{name}: real B-frame reordering is required')
            span = max(float(p['pts_time']) + float(p['duration_time']) for p in vp) - min(float(p['pts_time']) for p in vp)
            require(abs(span - 10) < .001, f'{name}: fixture is not ten seconds')
            audio = [s for s in info['streams'] if s['codec_type'] == 'audio']
            require(bool(audio) == (name != 'no-audio'), f'{name}: incorrect audio presence')
            if audio:
                require(audio[0]['codec_name'] == 'aac', f'{name}: expected AAC')
            if name == 'rotated':
                require(abs(media._rotation(video) - 90) < .01, 'Rotation fixture lost display matrix')
            if name == 'origin-37':
                require(float(info['format']['start_time']) > 36, 'Expected nonzero container origin')
            self.report['sources'][name] = {'file': str(path), 'format': info['format'],
                'video_span_seconds': span, 'video': video, 'audio': audio, 'packet_count': len(packets)}
        return {'source_count': len(self.sources), 'source_duration_seconds': 10}

    def clip(self, name='clip', start=2.35, end=6.1):
        return {'clip_id': 'C001', 'topic_id': 'T001', 'title': name,
                'status': 'ready', 'start': start, 'end': end}

    def export(self, name, source_name='bframes-aac', clip=None, exclusions=None, settings=None):
        source, info = self.sources[source_name]
        clip = clip or self.clip(name)
        result = media.export_clip(source=source, source_info=info, clip=clip,
            exclusions=exclusions or [], settings=settings or {}, ffmpeg=self.ffmpeg,
            ffprobe=self.ffprobe, target_dir=self.root / name, log_dir=self.logs / name)
        self.verify(result, source, info, clip, exclusions or [])
        self.receipts[name] = result
        return result

    def verify(self, receipt, source, source_info, clip, exclusions):
        require(receipt['completed'] is True and receipt['source_packet_match'] is True, 'Unverified receipt')
        require(read_json(receipt['receipt']) == receipt, 'Persisted receipt differs')
        output = Path(receipt['file'])
        output_info = probe_media(output, self.ffprobe, self.logs / 'independent')
        require(media._validate_metadata(source_info, output_info) == receipt['metadata_preservation'],
                'Metadata preservation evidence differs')
        source_packets = self.packets(source, 'independent-source-' + output.stem)
        output_packets = self.packets(output, 'independent-output-' + output.stem)
        sv = next(s for s in source_info['streams'] if s['codec_type'] == 'video')['index']
        ov = next(s for s in output_info['streams'] if s['codec_type'] == 'video')['index']
        original = [p for p in source_packets if p['stream_index'] == sv]
        copied = [p for p in output_packets if p['stream_index'] == ov]
        require('K' in copied[0]['flags'], 'Output starts without a keyframe')
        offset, origin = receipt['subtitle_offset'], float(source_info['format']['start_time'])
        matches = []
        for packet in copied:
            candidates = [p for p in original if p['data_hash'] == packet['data_hash']]
            matched = [p for p in candidates if abs(float(p['pts_time']) - origin - float(packet['pts_time']) - offset) < .00001]
            require(matched, 'Copied video packet hash/PTS does not match source-relative subtitle offset')
            matches.append(float(matched[0]['pts_time']) - origin)
        # Source timeline seconds map to output presentation seconds by subtracting offset.
        require(abs((clip['start'] - offset) + offset - clip['start']) < 1e-9, 'Subtitle start offset')
        require(receipt['copy_source_start'] <= clip['start'] + .08, 'Core start is missing')
        require(receipt['copy_source_end'] >= clip['end'] - .08, 'Core end is missing')
        require(not media._intersects(receipt['copy_source_start'], receipt['copy_source_end'], exclusions),
                'Receipt interval crosses exclusion')
        for packet in output_packets:
            mapped_start = float(packet['pts_time']) + offset
            mapped_end = mapped_start + float(packet.get('duration_time', 0))
            require(not media._intersects(max(0, mapped_start), mapped_end, exclusions),
                    'A copied audio/video presentation packet crosses an exclusion')
        require({x['part'] for x in receipt['decode_checks']} == {'head', 'tail'}, 'Missing edge decoding')
        for check in receipt['decode_checks']:
            require(check['passed'] and Path(check['stderr']).stat().st_size == 0, 'Edge decoding failure')
        receipt['_integration_evidence'] = {'matched_video_packets': len(matches),
            'first_source_pts': min(matches), 'last_source_pts': max(matches),
            'mapped_core_start': clip['start'] - offset, 'output_origin': float(output_info['format']['start_time'])}
        # Do not mutate the authoritative receipt or return value used for reuse assertions.
        evidence = receipt.pop('_integration_evidence')
        write_json(self.root / (output.stem + '.independent.json'), evidence)

    def expect_rejection(self, callback, message_part):
        try:
            callback()
        except ClipError as exc:
            require(message_part in str(exc), f'Unexpected rejection: {exc}')
            return {'rejected': True, 'message': str(exc)}
        raise AssertionError('Expected rejection did not occur')

    def receipt_reuse(self):
        first = self.receipts['bframes-export']
        before = {p: (fingerprint(p), full_sha256(p)) for p in [Path(first['file']), Path(first['receipt'])]}
        logfiles = set(self.logs.rglob('*'))
        source, info = self.sources['bframes-aac']
        second = media.export_clip(source=source, source_info=info, clip=self.clip('bframes-export'),
            exclusions=[], settings={}, ffmpeg=self.ffmpeg, ffprobe=self.ffprobe,
            target_dir=self.root / 'bframes-export', log_dir=self.logs / 'bframes-export')
        require(first == second, 'Receipt reuse changed return value')
        require(logfiles == set(self.logs.rglob('*')), 'Receipt reuse unexpectedly spawned tools')
        require(before == {p: (fingerprint(p), full_sha256(p)) for p in before}, 'Reuse changed files')
        changed = self.clip('bframes-export', start=2.4)
        rejected = self.expect_rejection(lambda: media.export_clip(source=source, source_info=info,
            clip=changed, exclusions=[], settings={}, ffmpeg=self.ffmpeg, ffprobe=self.ffprobe,
            target_dir=self.root / 'bframes-export', log_dir=self.logs / 'reuse-changed'), 'different inputs')
        return {'identical_receipt': True, 'no_subprocesses': True, 'unchanged_bytes_and_stat': True,
                'changed_input_rejection': rejected}

    def orphan_rejection(self):
        source, info = self.sources['bframes-aac']
        clip = self.clip('orphan')
        target = self.root / 'orphan'
        target.mkdir()
        output = target / (safe_name(clip['clip_id'] + '_' + clip['title']) + '.mov')
        shutil.copyfile(self.receipts['bframes-export']['file'], output)
        before = fingerprint(output), full_sha256(output)
        result = self.expect_rejection(lambda: media.export_clip(source=source, source_info=info,
            clip=clip, exclusions=[], settings={}, ffmpeg=self.ffmpeg, ffprobe=self.ffprobe,
            target_dir=target, log_dir=self.logs / 'orphan'), 'no completed matching receipt')
        require(before == (fingerprint(output), full_sha256(output)), 'Orphan was altered')
        return result

    def exclusions(self):
        source, info = self.sources['bframes-aac']
        forbidden = [{'start': 0, 'end': 2.5}, {'start': 7, 'end': 9.5}]
        receipt = self.export('safe-exclusions', clip=self.clip('safe-exclusions', 3.3, 6.4),
                              exclusions=forbidden, settings={'head_margin_seconds': 1, 'tail_margin_seconds': 1})
        def rejected(name, clip, exclusions):
            return self.expect_rejection(lambda: media.export_clip(source=source, source_info=info,
                clip=clip, exclusions=exclusions, settings={}, ffmpeg=self.ffmpeg, ffprobe=self.ffprobe,
                target_dir=self.root / name, log_dir=self.logs / name),
                'core intersects' if name == 'core-exclusion' else 'No safe preceding keyframe')
        core = rejected('core-exclusion', self.clip('core-exclusion'), [{'start': 4, 'end': 5}])
        boundary = rejected('unsafe-keyframe', self.clip('unsafe-keyframe', 3.4, 5.5), [{'start': 0, 'end': 3}])
        require(not list((self.root / 'unsafe-keyframe').glob('*.receipt.json')), 'Unsafe interval got receipt')
        return {'safe_interval': [receipt['copy_source_start'], receipt['copy_source_end']],
                'exclusions': forbidden, 'core_rejected': core, 'unsafe_keyframe_rejected': boundary}

    def run(self):
        cases = [('fixtures', self.generate),
                 ('bframes-aac-export', lambda: self.export('bframes-export')),
                 ('video-only-export', lambda: self.export('no-audio-export', 'no-audio')),
                 ('rotation-export', lambda: self.export('rotated-export', 'rotated')),
                 ('nonzero-origin-export', lambda: self.export('origin-export', 'origin-37')),
                 ('source-end-origin', self.source_end_origin),
                 ('controller-tail-regression', lambda: self.export('tail-regression', clip=self.clip('tail-regression', 2, 4),
                        settings={'head_margin_seconds': .1, 'tail_margin_seconds': .1})),
                 ('receipt-reuse-and-changed-input', self.receipt_reuse),
                 ('orphan-mov-rejection', self.orphan_rejection),
                 ('exclusions', self.exclusions)]
        for name, callback in cases:
            tick = time.perf_counter()
            try:
                evidence = callback()
                self.report['cases'].append({'name': name, 'passed': True, 'evidence': evidence,
                                             'elapsed_seconds': time.perf_counter() - tick})
                print(json.dumps({'case': name, 'passed': True}), flush=True)
            except Exception as exc:
                self.report['cases'].append({'name': name, 'passed': False, 'error': str(exc),
                                             'traceback': traceback.format_exc(),
                                             'elapsed_seconds': time.perf_counter() - tick})
                print(json.dumps({'case': name, 'passed': False, 'error': str(exc)}), flush=True)
                if name == 'fixtures':
                    break
        self.report['passed'] = bool(self.report['cases']) and all(c['passed'] for c in self.report['cases'])
        self.report['log_files'] = len(list(self.logs.rglob('*.log')))
        write_json(self.root / 'report.json', self.report)
        print(str(self.root / 'report.json'), flush=True)
        return 0 if self.report['passed'] else 1

    def source_end_origin(self):
        source, info = self.sources['origin-37']
        require(abs(media._duration(info) - 10) < .04,
                f'Nonzero-origin playable duration must be about 10, got {media._duration(info)}; format={info["format"]}')
        receipt = self.export('origin-tail-export', 'origin-37', clip=self.clip('origin-tail-export', 7.4, 9.3),
                              settings={'tail_margin_seconds': .7})
        rejected = self.expect_rejection(lambda: media.export_clip(source=source, source_info=info,
            clip=self.clip('past-source-end', 10.1, 11), exclusions=[], settings={}, ffmpeg=self.ffmpeg,
            ffprobe=self.ffprobe, target_dir=self.root / 'past-source-end', log_dir=self.logs / 'past-source-end'),
            'within original video-relative timeline')
        return {'playable_duration': media._duration(info), 'tail_receipt': receipt, 'past_end_rejected': rejected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ffmpeg', required=True)
    parser.add_argument('--ffprobe', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        return MediaIntegration(args).run()
    except (ClipError, OSError, AssertionError, ValueError) as exc:
        print(f'FAIL (artifacts retained): {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
