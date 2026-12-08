"""Short synthetic integration tests for media export; artifacts are retained."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import unittest
import uuid


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PACKAGE_ROOT / 'scripts'
sys.path.insert(0, str(SCRIPTS))

from common import ClipError, probe_media, run_command  # noqa: E402
from media import export_clip, source_duration  # noqa: E402


def _tools():
    workspace = PACKAGE_ROOT.parent.parent
    bundled = workspace / 'motion-render-test' / 'ffmpeg' / 'ffmpeg-9.1-essentials_build' / 'bin'
    ffmpeg = shutil.which('ffmpeg') or (str(bundled / 'ffmpeg.exe') if (bundled / 'ffmpeg.exe').is_file() else None)
    ffprobe = shutil.which('ffprobe') or (str(bundled / 'ffprobe.exe') if (bundled / 'ffprobe.exe').is_file() else None)
    return ffmpeg, ffprobe


FFMPEG, FFPROBE = _tools()


@unittest.skipUnless(FFMPEG and FFPROBE, 'Existing FFmpeg and FFprobe are required; no installation attempted')
class MediaExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validation_root = PACKAGE_ROOT / '.validation'
        cls.run_root = cls.validation_root / ('media-' + uuid.uuid4().hex)
        cls.run_root.mkdir(parents=True, exist_ok=False)
        cls.tool_logs = cls.run_root / 'tool-logs'

    def case_root(self, name):
        path = self.run_root / name
        path.mkdir(parents=True, exist_ok=False)
        return path

    def make_source(self, root: Path, *, audio: bool, nonzero_origin: bool = False,
                    audio_delay_seconds: float = 0.0) -> tuple[Path, dict]:
        source = root / ('source-audio.mp4' if audio else 'source-video-only.mp4')
        command = [FFMPEG, '-nostdin', '-hide_banner', '-loglevel', 'error', '-n',
                   '-f', 'lavfi', '-i', 'testsrc=size=160x90:rate=25:duration=4']
        if audio:
            if audio_delay_seconds:
                command += ['-itsoffset', f'{audio_delay_seconds:.6f}']
            command += ['-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=4',
                        '-map', '0:v:0', '-map', '1:a:0']
        else:
            command += ['-map', '0:v:0']
        command += ['-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p']
        if audio:
            command += ['-c:a', 'aac', '-b:a', '96k', '-shortest']
        if nonzero_origin:
            command += ['-output_ts_offset', '5']
        command += [str(source)]
        run_command(command, root / 'fixture-logs', 'fixture-' + source.stem)
        info = probe_media(source, FFPROBE, root / 'probe-logs')
        return source, info

    def export(self, source, info, root, *, start=0.8, end=2.37, stem='001'):
        target = root / 'delivery-topic'
        work = root / 'private-work'
        result = export_clip(source=source, source_info=info,
                             clip={'clip_id': 'C001', 'topic_id': 'T001',
                                   'topic_title': '测试话题', 'start': start,
                                   'end': end, 'match_start': start, 'stem': stem},
                             ffmpeg=FFMPEG, ffprobe=FFPROBE,
                             target_dir=target, work_dir=work)
        return target, work, result

    def test_source_duration_uses_video_span_not_nonzero_absolute_end_pts(self):
        info = {
            'format': {'start_time': '5.000000', 'duration': '9.000000'},
            'streams': [
                {'codec_type': 'video', 'start_time': '5.000000', 'duration': '4.000000'},
                {'codec_type': 'audio', 'start_time': '5.000000', 'duration': '4.032000'},
            ],
        }
        self.assertEqual(source_duration(info), 4.0)

    def test_audio_export_precise_times_and_private_cache_resume(self):
        root = self.case_root('audio-resume')
        source, info = self.make_source(root, audio=True)
        target, work, result = self.export(source, info, root)
        self.assertEqual(result['source_start'], 0.8)
        self.assertEqual(result['source_end'], 2.37)
        self.assertTrue(result['reencoded'])
        self.assertFalse(result['reused'])
        self.assertLessEqual(abs(result['duration'] - (2.37 - 0.8)), result['precision_seconds'])
        self.assertLessEqual(abs(result['video_start_time']), result['precision_seconds'])
        self.assertIsNotNone(result['audio_start_time'])
        self.assertLessEqual(abs(result['audio_video_offset']), result['precision_seconds'])
        self.assertTrue(Path(result['file']).is_file())
        self.assertEqual([path.name for path in target.iterdir() if path.is_file()], ['001.mov'])
        cache = work / '001.media.json'
        self.assertTrue(cache.is_file())
        self.assertFalse(any(path.suffix.lower() in {'.json', '.log'} for path in target.iterdir()))

        output_info = probe_media(result['file'], FFPROBE, work / 'verification-logs')
        output_video = next(item for item in output_info['streams'] if item.get('codec_type') == 'video')
        self.assertGreater(int(output_video.get('has_b_frames', 0)), 0)
        self.assertLessEqual(abs(float(output_video['start_time'])), result['precision_seconds'])
        self.assertTrue(any(item.get('codec_type') == 'audio' for item in output_info['streams']))
        resumed = self.export(source, info, root)[2]
        self.assertTrue(resumed['reused'])
        self.assertEqual(resumed['file'], result['file'])
        self.assertEqual(resumed['size_bytes'], result['size_bytes'])

    def test_video_only_export_has_no_synthetic_audio(self):
        root = self.case_root('video-only')
        source, info = self.make_source(root, audio=False)
        target, work, result = self.export(source, info, root, start=0.4, end=1.76)
        output_info = probe_media(result['file'], FFPROBE, work / 'verify-logs')
        kinds = [item.get('codec_type') for item in output_info['streams']]
        self.assertIn('video', kinds)
        self.assertNotIn('audio', kinds)
        self.assertLessEqual(abs(result['duration'] - 1.36), result['precision_seconds'])
        self.assertEqual([path.name for path in target.iterdir() if path.is_file()], ['001.mov'])

    def test_nonzero_origin_tail_cut_uses_video_relative_duration(self):
        root = self.case_root('nonzero-origin-tail')
        source, info = self.make_source(root, audio=True, nonzero_origin=True)
        origin = float(info.get('format', {}).get('start_time', '0'))
        self.assertGreater(origin, 0.0, json.dumps(info.get('format', {}), ensure_ascii=False))
        self.assertEqual(source_duration(info), 4.0)
        end = source_duration(info)
        target, work, result = self.export(source, info, root, start=2.7, end=end)
        self.assertEqual(result['source_start'], 2.7)
        self.assertEqual(result['source_end'], 4.0)
        self.assertLessEqual(abs(result['duration'] - 1.3), result['precision_seconds'])
        self.assertLessEqual(abs(result['video_start_time']), result['precision_seconds'])
        self.assertIsNotNone(result['audio_start_time'])
        output_info = probe_media(result['file'], FFPROBE, work / 'verify-logs')
        self.assertAlmostEqual(float(output_info['streams'][0]['duration']), 1.3,
                               delta=result['precision_seconds'])
        self.assertTrue((target / '001.mov').is_file())

    def test_delayed_audio_offset_is_not_independently_zeroed(self):
        root = self.case_root('delayed-audio')
        source, info = self.make_source(root, audio=True, audio_delay_seconds=0.35)
        video = next(item for item in info['streams'] if item.get('codec_type') == 'video')
        audio = next(item for item in info['streams'] if item.get('codec_type') == 'audio')
        source_delay = float(audio['start_time']) - float(video['start_time'])
        self.assertGreater(source_delay, 0.2, json.dumps(info['streams'], ensure_ascii=False))
        target, work, result = self.export(source, info, root, start=0.1, end=1.5)
        expected_delay = source_delay - 0.1
        self.assertLessEqual(abs(result['video_start_time']), result['precision_seconds'])
        self.assertGreater(result['audio_video_offset'], 0.1)
        self.assertAlmostEqual(result['audio_video_offset'], expected_delay,
                               delta=result['precision_seconds'])
        self.assertLessEqual(abs(result['duration'] - 1.4), result['precision_seconds'])
        self.assertTrue((target / '001.mov').is_file())

    def test_untracked_output_is_not_overwritten(self):
        root = self.case_root('untracked-output')
        source, info = self.make_source(root, audio=False)
        target = root / 'delivery-topic'
        target.mkdir()
        output = target / '001.mov'
        output.write_bytes(b'preserved untracked output')
        with self.assertRaisesRegex(ClipError, 'no matching private media cache'):
            self.export(source, info, root)
        self.assertEqual(output.read_bytes(), b'preserved untracked output')

    def test_changed_output_fingerprint_blocks_resume(self):
        root = self.case_root('changed-output')
        source, info = self.make_source(root, audio=False)
        target, work, result = self.export(source, info, root)
        output = Path(result['file'])
        with output.open('ab') as stream:
            stream.write(b'changed-after-export')
        with self.assertRaisesRegex(ClipError, 'fingerprint changed'):
            self.export(source, info, root)
        self.assertTrue((work / '001.media.json').is_file())
        self.assertGreater(output.stat().st_size, 0)

    def test_same_stem_different_clip_signature_cannot_reuse(self):
        root = self.case_root('signature-mismatch')
        source, info = self.make_source(root, audio=False)
        self.export(source, info, root, start=0.4, end=1.4)
        with self.assertRaisesRegex(ClipError, 'does not match this clip'):
            self.export(source, info, root, start=0.5, end=1.5)
        self.assertTrue((root / 'delivery-topic' / '001.mov').is_file())

    def test_invalid_interval_rejected_before_export(self):
        root = self.case_root('invalid-interval')
        source, info = self.make_source(root, audio=False)
        with self.assertRaisesRegex(ClipError, 'inside source-relative duration'):
            self.export(source, info, root, start=2.0, end=4.5)
        self.assertFalse((root / 'delivery-topic' / '001.mov').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
