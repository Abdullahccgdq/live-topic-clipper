"""Run the same stage sequentially for independent recordings."""
import argparse
from pathlib import Path
from clipper import main, emit, load_job
from common import ClipError, read_json


def batch(stage, path):
    path = Path(path).resolve()
    rows = read_json(path)
    if not isinstance(rows, list) or not rows:
        raise ClipError('Expected a nonempty array of jobs')
    outputs, tasks = set(), []
    for row in rows:
        job, config = load_job(path.parent / row['job'])
        dest = Path(config['output_dir'])
        if dest in outputs:
            raise ClipError('Use distinct output directories')
        outputs.add(dest)
        args = [stage, '--job', str(job)]
        if stage != 'prepare':
            args.extend(['--plan', str((path.parent / row['plan']).resolve(strict=True))])
        tasks.append(args)
    failures = []
    for i, args in enumerate(tasks, 1):
        if main(args):
            failures.append(i)
        emit('batch_progress', completed=i, total=len(tasks), failed=failures)
    return 2 if failures else 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('prepare','export','check'))
    parser.add_argument('manifest')
    opts = parser.parse_args()
    try:
        raise SystemExit(batch(opts.stage, opts.manifest))
    except (ClipError, OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
