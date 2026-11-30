"""Replay CV passage counts in the existing SUMO fixture with explicit assumptions."""
import argparse
import csv
import json
import math
from pathlib import Path
import subprocess
import sys
from src.vision import ARMS, ROOT, write_json


def prepare(run_dir, out, allow_partial=False):
    result = json.loads((run_dir / 'result.json').read_text())
    unknown = result['manifest'].get('incomplete_coverage_arms', result['manifest']['unknown_arms'])
    if unknown and not allow_partial:
        raise ValueError('Unknown approaches: ' + ', '.join(unknown) + '. Explicit --assume-unobserved-zero is required for an illustrative replay.')
    duration = math.ceil(result['duration_s'])
    if duration < 2:
        raise ValueError('Video is too short for an experiment')
    config = json.loads((ROOT / 'simulation/demo.json').read_text())
    config.update(name='video-count-replay-synthetic-geometry', warmup_s=0,
        demand_evidence='field', demand_source=result['source']['page'] +
        '; YOLO11 estimates: ' + result['manifest'].get('count_semantics', 'line passages') + '. Not manual truth. ' +
        ('UNOBSERVED APPROACHES ASSUMED EMPTY: ' + ', '.join(unknown) if unknown else 'All configured approaches observed.'))
    out.mkdir(parents=True, exist_ok=False)
    write_json(out / 'config.json', config)
    with (out / 'counts.csv').open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['start_s', 'end_s', 'arm', 'count', 'source'])
        w.writeheader()
        for start in range(0, duration, 10):
            end = min(duration, start + 10)
            for arm in ARMS:
                w.writerow(dict(start_s=start, end_s=end, arm=arm,
                    count=sum(e['arm'] == arm and start <= e['time_s'] < end for e in result['events']),
                    source=config['demand_source']))
    write_json(out / 'assumptions.json', dict(unknown_arms_assumed_empty=unknown,
        geometry='Original synthetic through-only fixture; NOT the filmed intersection',
        initial_queues='Not transferred from footage; simulation starts empty',
        control_observations='SUMO ideal queues, not video queue estimates',
        demand='CV passage-count replay; not validated upstream arrival demand',
        observed_video_sha256=result['manifest']['video_sha256']))
    return out / 'config.json', out / 'counts.csv'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--assume-unobserved-zero', action='store_true')
    a = p.parse_args()
    config, counts = prepare(a.run, a.out, a.assume_unobserved_zero)
    subprocess.run([sys.executable, '-m', 'src.sumo_experiment', '--config', str(config),
        '--counts', str(counts), '--seeds', '1', '2', '3', '--out', str(a.out / 'benchmark')],
        cwd=ROOT, check=True)
    subprocess.run([sys.executable, 'meeting_demo.py', '--config', str(config),
        '--counts', str(counts), '--out', str(a.out / 'replay')], cwd=ROOT, check=True)


if __name__ == '__main__':
    main()
