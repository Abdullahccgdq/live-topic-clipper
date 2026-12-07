"""Build a reviewable skill ZIP from an explicit allowlist. Never install or delete."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

from common import ClipError, full_sha256, write_json

ROOT = Path(__file__).resolve().parents[1]
TOP_FILES = ('SKILL.md', 'README.md', 'CONTRACT.md', 'VALIDATION.md')
DIRECTORIES = ('scripts', 'tests', 'examples', 'schemas', 'references')
EXTENSIONS = {'.py', '.md', '.json', '.csv', '.srt'}


def build(output):
    output = Path(output).expanduser().resolve()
    if output.exists():
        raise ClipError(f'ZIP output already exists; select a new name: {output}')
    files = []
    for name in TOP_FILES:
        path = ROOT / name
        if not path.is_file() or path.is_symlink():
            raise ClipError(f'Required package document missing/unsafe: {path}')
        files.append(path)
    for directory in DIRECTORIES:
        for path in sorted((ROOT / directory).rglob('*')):
            if path.is_symlink():
                raise ClipError(f'Symlink cannot be packaged: {path}')
            if path.is_file() and path.suffix in EXTENSIONS:
                if any(part.startswith('.') or part == '__pycache__' for part in path.relative_to(ROOT / directory).parts):
                    continue
                files.append(path)
    records = [{'path': path.relative_to(ROOT).as_posix(), 'size_bytes': path.stat().st_size,
                'sha256': full_sha256(path)} for path in sorted(files)]
    if len({item['path'] for item in records}) != len(records):
        raise ClipError('Duplicate ZIP entry')
    manifest = {'schema_version': 1, 'name': 'live-topic-clipper', 'version': '1.0.0',
                'files': records, 'scope': 'skill source/docs/examples/tests only; no original footage, model, interpreter, validation artifacts, or user results'}
    encoded = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, mode='x', compression=zipfile.ZIP_DEFLATED) as archive:
        for path, record in zip(sorted(files), records):
            payload = path.read_bytes()
            if hashlib.sha256(payload).hexdigest() != record['sha256']:
                raise ClipError(f'Package source changed while building: {path}')
            archive.writestr('live-topic-clipper/' + record['path'], payload)
        archive.writestr('live-topic-clipper/PACKAGE-MANIFEST.json', encoded)
    # Reopen and verify every entry, not merely ZIP CRC or existence.
    with zipfile.ZipFile(output, 'r') as archive:
        if len(archive.namelist()) != len(records) + 1 or archive.testzip() is not None:
            raise ClipError('ZIP entry/CRC validation failed')
        for record in records:
            payload = archive.read('live-topic-clipper/' + record['path'])
            if len(payload) != record['size_bytes'] or hashlib.sha256(payload).hexdigest() != record['sha256']:
                raise ClipError('ZIP entry checksum failed: ' + record['path'])
    report = {'schema_version': 1, 'file': str(output), 'sha256': full_sha256(output),
              'size_bytes': output.stat().st_size, 'entry_count': len(records) + 1,
              'all_entry_sha256_verified': True, 'manifest': manifest}
    write_json(output.with_suffix(output.suffix + '.verification.json'), report)
    print(json.dumps({k: v for k, v in report.items() if k != 'manifest'}, ensure_ascii=False))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    try:
        build(args.output)
    except (ClipError, OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f'Build failed; artifacts retained: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
