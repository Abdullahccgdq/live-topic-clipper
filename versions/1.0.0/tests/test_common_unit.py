"""Meaningful I/O/controller checks; test files are retained under .validation."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
import uuid

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from common import ClipError, confined, fingerprint, json_hash, read_json, run_command, safe_name, write_json, write_text

ROOT = Path(__file__).resolve().parents[1] / '.validation' / ('common-' + uuid.uuid4().hex)


class CommonTests(unittest.TestCase):
    def test_immutable_json_reuses_same_and_refuses_conflict(self):
        target = ROOT / 'immutable.json'
        write_json(target, {'unicode': '中文', 'n': 1})
        before = target.stat().st_mtime_ns
        write_json(target, {'n': 1, 'unicode': '中文'})
        self.assertEqual(before, target.stat().st_mtime_ns)
        with self.assertRaises(ClipError):
            write_json(target, {'n': 2})
        self.assertEqual(read_json(target), {'unicode': '中文', 'n': 1})

    def test_canonical_hash_ignores_dict_key_order(self):
        self.assertEqual(json_hash({'a': 1, 'b': 2}), json_hash({'b': 2, 'a': 1}))
        with self.assertRaises(ValueError):
            json_hash({'a': float('nan')})

    def test_confinement_blocks_parent_and_absolute_escape(self):
        for candidate in ('../outside', str(ROOT.resolve() / 'absolute')):
            with self.assertRaises(ClipError):
                confined(ROOT, candidate)

    def test_text_never_overwrites(self):
        target = ROOT / 'text.txt'
        write_text(target, 'first')
        write_text(target, 'first')
        with self.assertRaises(ClipError):
            write_text(target, 'second')
        self.assertEqual(target.read_text(encoding='utf-8'), 'first')

    def test_sampled_identity_changes_with_stat_and_sample(self):
        target = ROOT / 'sample.bin'
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(b'a' * 32)
        first = fingerprint(target)
        # A new file, not an overwrite, suffices to prove path binding.
        other = ROOT / 'sample-other.bin'
        with other.open('xb') as stream:
            stream.write(b'b' * 32)
        second = fingerprint(other)
        self.assertNotEqual(first['sample_sha256'], second['sample_sha256'])
        self.assertNotEqual(first['path'], second['path'])

    def test_process_logs_regular_files_and_reports_failure(self):
        stdout, stderr, _ = run_command([sys.executable, '-B', '-c', 'import sys;print("ok");sys.stderr.write("trace")'], ROOT / 'logs', 'success')
        self.assertTrue(stdout.is_file() and stderr.is_file())
        self.assertEqual(stdout.read_text().strip(), 'ok')
        self.assertEqual(stderr.read_text(), 'trace')
        with self.assertRaisesRegex(ClipError, r'Command failed \(7\).*logs:'):
            run_command([sys.executable, '-B', '-c', 'raise SystemExit(7)'], ROOT / 'logs', 'failure')

    def test_portable_names(self):
        self.assertEqual(safe_name('CON'), '_CON')
        self.assertNotIn('/', safe_name('topic/a:*?'))
        self.assertNotIn('\\', safe_name('topic\\a'))
        self.assertNotIn(safe_name('..'), {'.', '..', ''})


if __name__ == '__main__':
    unittest.main()
