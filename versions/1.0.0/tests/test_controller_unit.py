"""Controller boundary/serialization checks without media processing."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from common import ClipError, full_sha256, json_hash, read_json, write_json, write_text
import clipper


class ControllerTests(unittest.TestCase):
    def test_subtitle_offset_and_cut_clamp(self):
        result = clipper.transcript_srt([{'start': 9.5, 'end': 11, 'text': '原转写文字'}], offset=10, duration=0.8)
        self.assertIn('00:00:00,000 --> 00:00:00,800', result)
        self.assertIn('原转写文字', result)
        self.assertEqual(clipper.transcript_srt([{'start': 1, 'end': 2, 'text': 'outside'}], offset=10, duration=1), '')

    def test_unknown_config_keys_rejected_before_subprocess(self):
        with self.assertRaisesRegex(ClipError, 'Unknown export keys'):
            clipper.only_keys({'head_margin_second': 1}, clipper.EXPORT_DEFAULTS, 'export')
        for value in (True, '12', float('nan'), -1):
            with self.assertRaises(ClipError):
                clipper.number(value, 'start')

    def test_payload_damage_rejected_before_trusting_file_paths(self):
        root = ROOT / '.validation' / ('controller-unit-' + uuid.uuid4().hex)
        write_json(root / 'delivery.json', {'completed': True, 'coverage_complete': True,
                                          'clips': [], 'delivery_payload_sha256': 'bad'})
        with self.assertRaisesRegex(ClipError, 'payload checksum'):
            clipper.verify_delivery(root)

    def test_import_hash_rechecked_before_read_and_publish(self):
        context = {'job': {'transcript': 'fixture.json'}, 'identity': {'transcript_sha256': 'expected'},
                   'duration': 12, 'run_dir': ROOT / '.validation' / ('mock-' + uuid.uuid4().hex)}
        with patch.object(clipper, 'full_sha256', return_value='changed'), patch.object(clipper, 'load_transcript') as load, patch.object(clipper, 'write_json') as publish:
            with self.assertRaisesRegex(ClipError, 'changed after preflight'):
                clipper.prepare_transcript(context)
            load.assert_not_called()
            publish.assert_not_called()
        with patch.object(clipper, 'full_sha256', side_effect=['expected', 'changed']), patch.object(clipper, 'load_transcript', return_value={'segments': []}), patch.object(clipper, 'write_json') as publish:
            with self.assertRaisesRegex(ClipError, 'changed while being read'):
                clipper.prepare_transcript(context)
            publish.assert_not_called()

    def test_topics_read_hash_race_stops_before_preflight(self):
        job = {'topics': 'fixture.csv'}
        with patch.object(clipper, 'load_job', return_value=(Path('job.json'), job)), patch.object(clipper, 'full_sha256', side_effect=['before', 'after']), patch.object(clipper, 'load_topics', return_value=[{'id': 'T001'}]), patch.object(clipper, 'probe_media') as probe:
            with self.assertRaisesRegex(ClipError, 'Topics changed'):
                clipper.prepare_run('job.json')
            probe.assert_not_called()

    def test_export_refuses_source_change_before_tool_call(self):
        context = {'job': {'video': 'source.mov'}, 'identity': {'source': {'identity': 'expected'}}}
        plan = {'clips': [{}]}
        with patch.object(clipper, 'validated_plan', return_value=(plan, ROOT / '.validation' / 'mock-plan', {})), patch.object(clipper, 'fingerprint', return_value={'identity': 'changed'}), patch.object(clipper, 'export_clip') as exporter:
            with self.assertRaisesRegex(ClipError, 'Source changed after review preflight'):
                clipper.export_plan(context, 'review.json')
            exporter.assert_not_called()

    def test_export_receipt_must_match_reviewed_source(self):
        context = {'job': {'video': 'source.mov', 'export': {}, 'tools': {'ffmpeg': 'ffmpeg', 'ffprobe': 'ffprobe'}},
                   'source_info': {}, 'identity': {'source': {'identity': 'expected'}},
                   'run_dir': ROOT / '.validation' / ('mock-' + uuid.uuid4().hex)}
        plan = {'clips': [{'status': 'ready', 'category': 'test', 'topic_id': 'T001'}], 'exclusions': []}
        with patch.object(clipper, 'validated_plan', return_value=(plan, ROOT / '.validation' / 'mock-plan', {})), patch.object(clipper, 'fingerprint', return_value={'identity': 'expected'}), patch.object(clipper, 'export_clip', return_value={'source_fingerprint': {'identity': 'changed'}}), patch.object(clipper, 'clip_sidecars') as sidecars:
            with self.assertRaisesRegex(ClipError, 'no longer matches the reviewed run identity'):
                clipper.export_plan(context, 'review.json')
            sidecars.assert_not_called()

    def test_delivery_index_full_hash_is_checked(self):
        root = ROOT / '.validation' / ('controller-index-' + uuid.uuid4().hex)
        write_text(root / 'index.csv', 'header\n')
        write_text(root / 'index.html', '<p>original</p>')
        indexes = {'csv': str((root / 'index.csv').resolve()), 'html': str((root / 'index.html').resolve()),
                   'csv_sha256': full_sha256(root / 'index.csv'), 'html_sha256': 'wrong-content-hash'}
        manifest = {'completed': True, 'coverage_complete': True, 'clips': [], 'held': [],
                    'unresolved_topic_ids': [], 'indexes': indexes}
        manifest['delivery_payload_sha256'] = json_hash(manifest)
        write_json(root / 'delivery.json', manifest)
        with self.assertRaisesRegex(ClipError, 'index content changed'):
            clipper.verify_delivery(root)


if __name__ == '__main__':
    unittest.main()
