"""Offline ASR cache lifecycle tests. No real model, optional import, or deletion."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import unittest
import uuid
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import asr
from common import ClipError, json_hash, read_json, write_json


class AsrLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / '.validation' / ('asr-' + uuid.uuid4().hex)
        self.root.mkdir(parents=True)
        audio = self.root / 'audio.wav'
        with wave.open(str(audio), 'wb') as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(16000)
            stream.writeframes(b'\0\0' * 32000)
        model = self.root / 'model-stub'
        model.mkdir()
        with (model / 'model.bin').open('xb') as stream:
            stream.write(b'not a model; cache merge test only')
        self.args = argparse.Namespace(audio=str(audio), model=str(model), output=str(self.root / 'cache'),
                                       device='cpu', compute_type='int8', chunk_seconds=1.0,
                                       context_seconds=0.1, language='zh', no_vad=False, merge_only=True)
        self.identity = asr.make_identity(audio=audio, model=model, device='cpu', compute_type='int8',
                                          chunk_seconds=1.0, context_seconds=0.1, language='zh', vad_filter=True)
        self.cache = Path(self.args.output) / json_hash(self.identity)

    def chunks(self, *, corrupt=False):
        for bounds in asr.chunk_ranges(2.0, 1.0, 0.1):
            start = bounds['start'] + 0.2
            segments = [{'start': start, 'end': start + 0.3, 'text': '虚构测试词',
                         'words': [{'start': start, 'end': start + 0.3, 'text': '虚构测试词', 'probability': 0.95}],
                         'avg_logprob': -0.12, 'no_speech_prob': 0.02}]
            part = {'schema_version': 1, 'cache_key': json_hash(self.identity), 'identity': self.identity,
                    'bounds': bounds, 'completed': True, 'segments': segments,
                    'segments_sha256': 'corrupt' if corrupt else json_hash(segments), 'seconds_elapsed': 0.0}
            write_json(self.cache / f'chunk_{bounds["index"]:06d}.json', part)

    def test_missing_chunks_merge_only_refuses_without_inference(self):
        with self.assertRaisesRegex(ClipError, 'Merge-only needs complete chunks'):
            asr.transcribe(self.args)
        self.assertFalse((self.cache / 'transcript.json').exists())

    def test_complete_cache_merges_and_resumes_without_loading_model(self):
        self.chunks()
        before_imports = set(sys.modules)
        path = asr.transcribe(self.args)
        data = read_json(path)
        self.assertEqual(data['segments_sha256'], json_hash(data['segments']))
        self.assertEqual([s['id'] for s in data['segments']], ['S000001', 'S000002'])
        self.assertIn('words', data['segments'][0])
        modified = path.stat().st_mtime_ns
        self.assertEqual(asr.transcribe(self.args), path)
        self.assertEqual(path.stat().st_mtime_ns, modified)
        self.assertEqual(data, read_json(path))
        self.assertNotIn('faster_whisper', set(sys.modules) - before_imports)

    def test_corrupted_chunk_does_not_publish_aggregate(self):
        self.chunks(corrupt=True)
        with self.assertRaisesRegex(ClipError, 'checksum'):
            asr.transcribe(self.args)
        self.assertFalse((self.cache / 'transcript.json').exists())

    def test_conflicting_existing_aggregate_is_not_overwritten(self):
        self.chunks()
        path = self.cache / 'transcript.json'
        write_json(path, {'broken': True})
        with self.assertRaisesRegex(ClipError, 'differs'):
            asr.transcribe(self.args)
        self.assertEqual(read_json(path), {'broken': True})

    def test_decoding_settings_isolate_cache(self):
        changed = asr.make_identity(audio=Path(self.args.audio), model=Path(self.args.model), device='cpu', compute_type='int8',
                                    chunk_seconds=1.0, context_seconds=0.1, language='zh', vad_filter=False)
        self.assertNotEqual(json_hash(changed), json_hash(self.identity))


if __name__ == '__main__':
    unittest.main()
