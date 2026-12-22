"""Read a local paired weekly journal and scalar audio levels without game access."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from focus_review import focus_summary
from peak_calibration import analyze


def review(path):
    stream = json.loads(path.read_text(encoding='utf8'))
    journal = path.with_name(path.stem.replace('calibration-', 'review-', 1) + '.jsonl')
    rows = [json.loads(line) for line in journal.read_text(encoding='utf8').splitlines()]
    levels = stream.get('levels', [])
    visual = stream.get('visual', [])
    result = {'focus': focus_summary(rows), 'levels_by_focus': stream.get('levels_by_focus'),
              'stream': stream['stream'], 'error': stream.get('error')}
    # Flash timing is a diagnostic only. Never add these matches to training.
    for source in ('prompt','flash'):
        cues = [(t,key) for t,key,kind in visual if kind == source]
        metrics = analyze(levels,cues)
        metrics.pop('peak_times')
        metrics['unpaired_peaks'] = metrics.pop('false_positives')
        result[source] = metrics
    return result


if __name__ == '__main__':
    for filename in sys.argv[1:]:
        print(json.dumps(review(Path(filename)), ensure_ascii=False, indent=2, allow_nan=False))
