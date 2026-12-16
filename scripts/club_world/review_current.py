"""Compare proposed adjustments using the archived pre-competition forecasts."""
import csv
import json
from pathlib import Path

import numpy as np
from region_fit import change, estimate, probabilities

ROOT = Path(__file__).resolve().parent / 'evidence'
FIFA = ('FIFA Club World Cup', 'FIFA Intercontinental Cup')


def metrics(rows, key):
    p = np.array([r[key] for r in rows])
    y = np.array([r['outcome'] for r in rows], dtype=int)
    if not np.allclose(p.sum(axis=1), 1) or (p <= 0).any():
        raise ValueError('Invalid forecast')
    return dict(log_loss=float(-np.log(p[np.arange(len(y)), y]).mean()),
                brier=float(((p - np.eye(3)[y])**2).sum(axis=1).mean()))


def compare(rows, candidate):
    original, variant = (metrics(rows, key) for key in ('current', candidate))
    return dict(games=len(rows), current=original, **{candidate:variant},
                improves_both=all(variant[k] < original[k] for k in original))


def review():
    # Keep the same prior, time decay, covariance, outcomes, and scoring splits.
    # Restrict *training* to FIFA events to test the influence of the bilateral cups.
    rows = json.loads((ROOT / 'calibration-history.json').read_text())
    with (ROOT / 'calibration-matches.csv').open(newline='') as f:
        audit = {r['match_id']:r for r in csv.DictReader(f)}
    fifa = [r for r in rows if r['competition'] in FIFA]
    scored = [r for r in fifa if r['origin'] >= '2014-01-01']
    for origin in sorted(set(r['origin'] for r in scored)):
        games = [r for r in scored if r['origin'] == origin]
        for key, history in [('current', rows), ('fifa_only', fifa)]:
            offset, cov, _ = estimate(history, origin)
            dm, dv = change([g['home_region'] for g in games], [g['away_region'] for g in games], offset, cov)
            p = probabilities(dm + [g['mean'] for g in games], dv + [g['variance'] for g in games], 80)
            for g, probs in zip(games, p):
                g[key] = probs
                if key == 'current':
                    expected = [float(audit[g['match_id']]['cal_' + side]) for side in ('home','draw','away')]
                    if not np.allclose(probs, expected, atol=1e-7):
                        raise ValueError('Archived probabilities do not reproduce')
    groups = [r for r in scored if audit[r['match_id']]['population'] == '2025 groups']
    if len(groups) != 44:
        raise ValueError('Group population changed')
    result = dict(fifa=compare(scored, 'fifa_only'), groups_2025=compare(groups, 'fifa_only'))
    result['regional_pass'] = all(r['improves_both'] for r in result.values())
    # Negative log-odds tilt applied only to the English side. The draw is
    # symmetric and an even matchup loses approximately 25 rating points.
    with (ROOT / 'england-uefa-matches.csv').open(newline='') as f:
        games = list(csv.DictReader(f))
    for g in games:
        g['outcome'] = int(2 - 2 * float(g['actual_points']))
        g['current'] = np.array([float(g[k]) for k in ('english_win', 'draw', 'opponent_win')])
        p = g['current'] * 10.**(np.array([-1.,0.,1.])*25/400.)
        g['tilted'] = p / p.sum()
    result['england_all'] = compare(games, 'tilted')
    result['england_2026'] = compare([g for g in games if g['day'].startswith('2026-')], 'tilted')
    return result


if __name__ == '__main__':
    print(json.dumps(review(), indent=2))
