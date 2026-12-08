"""End-to-end CLI checks using a tiny, fictional synthetic source."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from common import ClipError, full_sha256, read_json, run_command, write_json, write_text
from clipper import subtitle_text

DEFAULT_BIN = ROOT.parent.parent / 'motion-render-test' / 'ffmpeg' / 'ffmpeg-9.1-essentials_build' / 'bin'
FFMPEG = os.environ.get('CLIPPER_FFMPEG') or shutil.which('ffmpeg') or str(DEFAULT_BIN / 'ffmpeg.exe')
FFPROBE = os.environ.get('CLIPPER_FFPROBE') or shutil.which('ffprobe') or str(DEFAULT_BIN / 'ffprobe.exe')


class SubtitleTests(unittest.TestCase):
    def test_clip_relative_srt_uses_real_words_when_present(self):
        transcript = {'segments': [{'start': 0, 'end': 4, 'text': '甲乙丙',
                                  'words': [{'start': 0, 'end': 1, 'text': '甲'},
                                            {'start': 1, 'end': 2, 'text': '乙'},
                                            {'start': 2, 'end': 4, 'text': '丙'}]}]}
        text = subtitle_text(transcript, 1, 2)
        self.assertIn('00:00:00,000 --> 00:00:01,000', text)
        self.assertIn('乙', text)
        self.assertNotIn('甲', text)
        self.assertNotIn('丙', text)

    def test_segment_without_words_is_not_fabricated(self):
        text = subtitle_text({'segments': [{'start': 1, 'end': 5, 'text': '整句内容'}]}, 2, 4)
        self.assertIn('00:00:00,000 --> 00:00:02,000', text)
        self.assertIn('整句内容', text)

    def test_no_transcript_interval_has_an_empty_srt(self):
        self.assertEqual(subtitle_text({'segments': []}, 1, 2), '')


@unittest.skipUnless(Path(FFMPEG).is_file() and Path(FFPROBE).is_file(), 'Provide existing FFMPEG/FFPROBE paths')
class ControllerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = ROOT / '.validation' / ('controller-' + uuid.uuid4().hex[:8])
        cls.work.mkdir(parents=True)
        cls.logs = cls.work / 'logs'
        cls.source = cls.work / 'fictional-source.mp4'
        run_command([FFMPEG, '-nostdin', '-hide_banner', '-v', 'error', '-n',
                     '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=36',
                     '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=36',
                     '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                     '-c:a', 'aac', '-shortest', str(cls.source)], cls.logs, 'build-source')
        write_text(cls.work / 'topics.csv', 'id,title,content\nA,外层话题,A相关\nB,内嵌话题,B相关\nC,未出现话题,C相关\n')
        transcript = {'segments': [{'start': 1, 'end': 10, 'text': 'A 第一段开头'},
                                   {'start': 10, 'end': 14, 'text': 'A 中嵌入的 B'},
                                   {'start': 14, 'end': 26, 'text': '回到 A 并继续'},
                                   {'start': 26, 'end': 30, 'text': '不在话题表的独立话题'},
                                   {'start': 30, 'end': 36, 'text': 'A 第二次出现'}]}
        write_json(cls.work / 'transcript.json', transcript)

    def setup_job(self, suffix):
        out = self.work / suffix
        path = self.work / (suffix + '.job.json')
        write_json(path, {'schema_version': 2, 'project_id': 'Synthetic extraction test',
                          'video': str(self.source), 'topics': str(self.work / 'topics.csv'),
                          'output_dir': str(out), 'tools': {'ffmpeg': FFMPEG, 'ffprobe': FFPROBE},
                          'transcript': str(self.work / 'transcript.json')})
        return path, out

    def command(self, *arguments):
        stdout, stderr, _ = run_command([sys.executable, '-B', str(ROOT / 'scripts/clipper.py'), *map(str, arguments)], self.logs, 'cli-' + str(arguments[0]))
        events = [json.loads(line) for line in stdout.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
        self.assertEqual(stderr.stat().st_size, 0)
        return events

    def test_nested_multiple_topic_delivery_and_resume(self):
        job, out = self.setup_job('nested')
        prepared = self.command('prepare', '--job', job)[-1]
        self.assertEqual(prepared['source_duration'], 36)
        context = self.command('context', '--job', job, '--at', '21')[-1]
        self.assertEqual(context['preceding_window'], {'start': 1, 'end': 21})
        plan = {'schema_version': 2, 'run_id': prepared['run_id'], 'clips': [
            {'topic_id': 'A', 'match_start': 21, 'start': 1, 'next_topic_start': 26},
            {'topic_id': 'B', 'match_start': 11, 'start': 10, 'next_topic_start': 14},
            {'topic_id': 'A', 'match_start': 31, 'start': 30, 'next_topic_start': None}],
            'not_found_topic_ids': ['C']}
        plan_path = self.work / 'nested.plan.json'
        write_json(plan_path, plan)
        completed = self.command('export', '--job', job, '--plan', plan_path)[-1]
        self.assertEqual((completed['topics'], completed['clips']), (2, 3))
        delivery = out / '交付'
        names = {p.relative_to(delivery).as_posix() for p in delivery.rglob('*') if p.is_file()}
        self.assertEqual(names, {'A_外层话题/说明.txt', 'A_外层话题/001.mov', 'A_外层话题/001.srt',
                                 'A_外层话题/002.mov', 'A_外层话题/002.srt',
                                 'B_内嵌话题/说明.txt', 'B_内嵌话题/001.mov', 'B_内嵌话题/001.srt'})
        a = (delivery / 'A_外层话题/说明.txt').read_text(encoding='utf-8')
        b = (delivery / 'B_内嵌话题/说明.txt').read_text(encoding='utf-8')
        self.assertIn('共找到 2 段', a)
        self.assertIn('00:00:01.000', a)
        self.assertIn('00:00:26.000', a)
        self.assertIn('00:00:30.000', a)
        self.assertIn('00:00:36.000', a)
        self.assertIn('包含该话题片段', a)
        self.assertIn('本段包含在', b)
        self.assertIn('A 中嵌入的 B', (delivery / 'A_外层话题/001.srt').read_text(encoding='utf-8'))
        self.assertIn('A 中嵌入的 B', (delivery / 'B_内嵌话题/001.srt').read_text(encoding='utf-8'))
        # Compare the exported SRT against the actual MOV presentation start,
        # so a missing mux-time compensation fails at the CLI delivery boundary.
        from common import clock, probe_media
        for relative in ('A_外层话题/001', 'A_外层话题/002', 'B_内嵌话题/001'):
            video_path = delivery / (relative + '.mov')
            info = probe_media(video_path, FFPROBE, self.logs)
            video = next(s for s in info['streams'] if s.get('codec_type') == 'video')
            cue_start = (delivery / (relative + '.srt')).read_text(encoding='utf-8').splitlines()[1].split(' --> ')[0]
            self.assertEqual(cue_start, clock(float(video['start_time']), True))
        before = {str(p): full_sha256(p) for p in delivery.rglob('*.mov')}
        self.command('export', '--job', job, '--plan', plan_path)
        self.assertEqual(before, {str(p): full_sha256(p) for p in delivery.rglob('*.mov')})
        checked = self.command('check', '--job', job, '--plan', plan_path)[-1]
        self.assertEqual(checked['clips'], 3)
        self.assertEqual(checked['not_found_topic_ids'], ['C'])
        # Preserve the original complete delivery and exercise incomplete copied subtitle.
        copied = self.work / 'copied-damaged-delivery'
        shutil.copytree(delivery, copied)
        (copied / 'A_外层话题/001.srt').write_text('模拟不完整字幕', encoding='utf-8')
        import clipper
        context_obj = clipper.open_run(job)
        plan_obj = clipper.extraction_plan(context_obj, plan_path)
        context_obj['job'] = {**context_obj['job'], 'output_dir': str(self.work / 'copied-damaged-wrapper')}
        # A separate wrapper keeps original data intact; use the copied directory as its delivery.
        wrapper_delivery = Path(context_obj['job']['output_dir']) / '交付'
        wrapper_delivery.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(copied, wrapper_delivery)
        with self.assertRaisesRegex(ClipError, 'Subtitle no longer matches'):
            clipper.check_delivery(context_obj, plan_obj)
        write_json(self.work / 'nested.report.json', {'passed': True, 'clips': 3, 'topics': 2,
                                                    'nested_outer_preserved': True, 'resume_unchanged': True,
                                                    'damaged_subtitle_rejected': True, 'delivery': str(delivery)})

    def test_zero_found_topics_does_not_invent_video(self):
        job, out = self.setup_job('zero')
        prepared = self.command('prepare', '--job', job)[-1]
        plan_path = self.work / 'zero.plan.json'
        write_json(plan_path, {'schema_version': 2, 'run_id': prepared['run_id'], 'clips': [],
                               'not_found_topic_ids': ['A', 'B', 'C']})
        completed = self.command('export', '--job', job, '--plan', plan_path)[-1]
        self.assertEqual(completed['clips'], 0)
        self.assertEqual(list((out / '交付').rglob('*.mov')), [])


if __name__ == '__main__':
    unittest.main()
