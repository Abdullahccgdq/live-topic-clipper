"""End-to-end CLI smoke/guard test on generated 12-second media. No deletion."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
import wave

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from common import ClipError, confined, full_sha256, read_json, run_command, write_json, write_text


def run(args):
    root = Path(args.output).expanduser().resolve()
    if root.exists():
        raise ClipError(f'Integration output must be a NEW directory; nothing is cleaned: {root}')
    root.mkdir(parents=True)
    logs = root / 'logs'
    media = root / 'source.mov'
    ffmpeg, ffprobe = str(Path(args.ffmpeg).resolve()), str(Path(args.ffprobe).resolve())
    run_command([ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-n',
                 '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=25:duration=12',
                 '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=12',
                 '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-g', '25', '-keyint_min', '25', '-sc_threshold', '0', '-bf', '2',
                 '-c:a', 'aac', '-shortest', str(media)], logs, 'generate')
    # Fictional transcript has no correspondence to the generated test tones.
    # This exercises contracts/containers, not ASR or semantic alignment.
    topics = [{'id': 'T001', 'title': 'Synthetic complete', 'content': 'fixture', 'category': 'test', 'blocked': False},
              {'id': 'T002', 'title': 'Synthetic partial', 'content': 'fixture', 'category': 'test', 'blocked': False},
              {'id': 'T003', 'title': 'Blocked fixture', 'content': 'fixture', 'category': 'test', 'blocked': True},
              {'id': 'T004', 'title': 'Explicitly absent', 'content': 'fixture', 'category': 'test', 'blocked': False},
              {'id': 'T005', 'title': 'Unresolved fixture', 'content': 'fixture', 'category': 'test', 'blocked': False}]
    write_json(root / 'topics.json', topics)
    transcript = {'segments': [
        {'id': 'S000001', 'start': 2.0, 'end': 3.0, 'text': '虚构的完整观点'},
        {'id': 'S000002', 'start': 3.2, 'end': 4.0, 'text': '虚构的总结'},
        {'id': 'S000003', 'start': 6.0, 'end': 6.5, 'text': '虚构的未完段'},
        {'id': 'S000004', 'start': 9.0, 'end': 9.5, 'text': '虚构的禁用段'}]}
    write_json(root / 'transcript.input.json', transcript)
    job = {'schema_version': 1, 'project_id': 'synthetic integration', 'video': 'source.mov',
           'topics': 'topics.json', 'transcript': 'transcript.input.json', 'output_dir': 'runs',
           'tools': {'ffmpeg': ffmpeg, 'ffprobe': ffprobe}, 'review': {'window_seconds': 4, 'context_seconds': 1},
           'export': {'head_margin_seconds': 0.1, 'tail_margin_seconds': 0.1}}
    write_json(root / 'job.json', job)
    commands = []
    def cli(command, *extra, jobfile='job.json', expected_failure=False):
        argv = [sys.executable, '-B', str(SCRIPTS / 'clipper.py'), command]
        if command != 'verify-delivery':
            argv += ['--job', str(root / jobfile)]
        argv += [str(value) for value in extra]
        try:
            stdout, stderr, _ = run_command(argv, logs, 'cli-' + command)
        except ClipError as exc:
            if not expected_failure:
                raise
            if not isinstance(expected_failure, str) or not str(exc).startswith('Command failed (2):') or '; logs: ' not in str(exc):
                raise ClipError(f'Unexpected execution failure instead of review rejection: {exc}') from exc
            out_path, err_path = str(exc).split('; logs: ', 1)[1].split('; ', 1)
            errors = [json.loads(line) for line in Path(out_path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]
            errors = [e for e in errors if e.get('event') == 'error']
            if len(errors) != 1 or expected_failure not in errors[0].get('message', ''):
                raise ClipError(f'Wrong rejection reason; expected {expected_failure}: {errors}') from exc
            commands.append({'command': command, 'expected_rejection': True, 'reason_verified': expected_failure,
                             'error': errors[0]['message'], 'stdout': out_path, 'stderr': err_path})
            return []
        if expected_failure:
            raise ClipError('Expected rejection did not occur: ' + command)
        events = [json.loads(line) for line in stdout.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
        commands.append({'command': command, 'stdout': str(stdout), 'stderr': str(stderr), 'passed': True})
        return events

    prepared = cli('prepare')
    run_event = next(item for item in prepared if item['event'] == 'run')
    run_dir = Path(run_event['run_dir'])
    packet_index = read_json(run_dir / 'review-packets/index.json')
    if len(packet_index['packets']) != 3:
        raise ClipError('Expected three four-second review packets')
    first_fp = full_sha256(run_dir / 'transcript.json')
    cli('prepare')
    if full_sha256(run_dir / 'transcript.json') != first_fp:
        raise ClipError('Repeat prepare changed canonical transcript')
    cli('export', '--review', run_dir / 'review.template.json', expected_failure='coverage is incomplete')
    duration = float(read_json(run_dir / 'run.json')['source_duration'])
    review = {'schema_version': 1, 'run_id': run_event['run_id'], 'coverage': [{'start': 0.0, 'end': duration}],
              'items': [
                  {'topic_id': 'T001', 'start': 2.0, 'end': 4.0, 'title': 'complete', 'status': 'ready',
                   'reason': 'synthetic fixture', 'evidence_ids': ['S000001', 'S000002'], 'exclusions': []},
                  {'topic_id': 'T002', 'start': 6.0, 'end': 6.5, 'title': 'partial', 'status': 'partial',
                   'reason': 'synthetic incomplete fixture', 'evidence_ids': ['S000003'], 'exclusions': []},
                  {'topic_id': 'T003', 'start': 9.0, 'end': 9.5, 'title': 'held', 'status': 'held',
                   'reason': 'blocked fixture', 'evidence_ids': ['S000004'],
                   'exclusions': [{'start': 8.5, 'end': 10.0, 'reason': 'blocked fixture interval'}]}],
              'not_observed_topic_ids': ['T004']}
    write_json(root / 'review.v1.json', review)
    bad = deepcopy(review)
    bad['items'][2]['status'] = 'ready'
    write_json(root / 'review.invalid-blocked.json', bad)
    cli('validate-review', '--review', root / 'review.invalid-blocked.json', expected_failure='Blocked topic')
    bad = deepcopy(review)
    bad['items'][0]['evidence_ids'] = ['S999999']
    write_json(root / 'review.invalid-evidence.json', bad)
    cli('export', '--review', root / 'review.invalid-evidence.json', expected_failure='unknown evidence id')
    validated = cli('validate-review', '--review', root / 'review.v1.json')
    plan_path = Path(next(e for e in validated if e['event'] == 'review_validated')['plan'])
    plan = read_json(plan_path)
    if plan['unresolved_topic_ids'] != ['T005'] or len(plan['held']) != 1:
        raise ClipError('Unresolved/held status was lost')
    finished = cli('export', '--review', root / 'review.v1.json')
    delivery = Path(next(item for item in finished if item['event'] == 'delivery_completed')['delivery'])
    manifest = read_json(delivery / 'delivery.json')
    if len(manifest['clips']) != 2 or {x['status'] for x in manifest['clips']} != {'ready', 'partial'}:
        raise ClipError('Expected complete+partial clips only')
    hashes = {clip['clip_id']: full_sha256(clip['file']) for clip in manifest['clips']}
    cli('export', '--review', root / 'review.v1.json')
    if hashes != {clip['clip_id']: full_sha256(clip['file']) for clip in manifest['clips']}:
        raise ClipError('Repeat export changed MOV content')
    cli('verify-delivery', '--delivery', delivery)
    # Exercise revised plan directory and leaf merge without writing over v1.
    leaf1 = deepcopy(review)
    leaf1['coverage'] = [{'start': 0.0, 'end': 5.0}]
    leaf1['items'] = review['items'][:1]
    leaf1['not_observed_topic_ids'] = []
    leaf2 = deepcopy(review)
    leaf2['coverage'] = [{'start': 5.0, 'end': duration}]
    leaf2['items'] = review['items'][1:]
    leaf2['not_observed_topic_ids'] = []
    write_json(root / 'leaf1.json', leaf1)
    write_json(root / 'leaf2.json', leaf2)
    cli('validate-review', '--review', root / 'leaf1.json', '--allow-partial-coverage')
    cli('export', '--review', root / 'leaf1.json', expected_failure='coverage is incomplete')
    combined = run_dir / 'combined.review.json'
    cli('combine-reviews', '--parts', root / 'leaf1.json', root / 'leaf2.json', '--output', combined)
    cli('validate-review', '--review', combined)
    # Audio extraction alone: validates WAV format/duration without model import.
    from clipper import extract_audio, prepare_run
    context = prepare_run(root / 'job.json')
    audio = extract_audio(context)
    if extract_audio(context) != audio:
        raise ClipError('Audio extraction did not reuse completed receipt')
    with wave.open(str(audio), 'rb') as stream:
        if stream.getnframes() != round(duration * 16000):
            raise ClipError('Extracted audio does not preserve source timeline length')
    # Changed effective config isolates run; misspelled settings fail.
    changed = deepcopy(job)
    changed['review']['context_seconds'] = 0.5
    write_json(root / 'job.changed.json', changed)
    changed_events = cli('inspect', jobfile='job.changed.json')
    if next(e for e in changed_events if e['event'] == 'run')['run_id'] == run_event['run_id']:
        raise ClipError('Changed settings reused old run')
    typo = deepcopy(job)
    typo['export']['head_margin_second'] = 0
    write_json(root / 'job.typo.json', typo)
    cli('inspect', jobfile='job.typo.json', expected_failure='Unknown export keys')
    report = {'schema_version': 1, 'passed': True, 'source': str(media), 'duration': duration,
              'delivery': str(delivery), 'commands': commands, 'clips': 2, 'held': 1,
              'unresolved': ['T005'], 'audio': str(audio),
              'limits': 'Synthetic image+tone; fictitious transcript. No real ASR inference, semantic alignment, full listening, or original footage processing.'}
    write_json(root / 'report.json', report)
    print(str(root / 'report.json'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ffmpeg', required=True)
    parser.add_argument('--ffprobe', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    try:
        run(args)
    except (ClipError, OSError, ValueError, KeyError) as exc:
        print(f'FAIL (artifacts retained): {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
