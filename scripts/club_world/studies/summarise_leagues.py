"""Pool league forecasts and resample intact forecast windows."""
import json
from pathlib import Path
import numpy as np
from league_comparison import ORIGINS

ROOT = Path(__file__).resolve().parents[1]
PRIMARY = ('other_system', 'cross_region')


def pool(rows, bootstrap=False):
    n = np.asarray([r['n'] for r in rows])
    sums = np.asarray([r['sums'] for r in rows])
    halves = np.asarray([r['half_delta'] for r in rows])
    scores = sums.sum(axis=0)/n.sum()
    delta = scores[1]-scores[0]
    out = dict(n=int(n.sum()), windows=len(rows), published=scores[0].tolist(),
               league=scores[1].tolist(), change=delta.tolist(),
               half_changes=(halves.sum(axis=0)/n.sum()).tolist())
    if 'points' in rows[0]:
        out['points'] = np.sum([r['points'] for r in rows], axis=0).tolist()
    if bootstrap and len(rows)>1:
        rng = np.random.default_rng(20261217)
        take = rng.integers(len(n), size=(10000,len(n)))
        changes = (sums[:,1]-sums[:,0])[take].sum(axis=1)/n[take].sum(axis=1)[:,None]
        out['paired_95'] = np.quantile(changes,[.025,.975],axis=0).T.tolist()
    return out


def evaluate(windows):
    if (tuple(r['origin'] for r in windows)!=ORIGINS or len({r['upstream'] for r in windows})!=1
            or any(r['through']>=s['origin'] for r,s in zip(windows,windows[1:]))
            or any(r['through']<r['origin'] for r in windows)):
        raise ValueError('Missing, overlapping or inconsistent training snapshots')
    for w in windows:
        s = w['scores']
        if s['all']['n'] != sum(s[k]['n'] for k in ('domestic','continental','cross_region')):
            raise ValueError('Match populations do not partition the window')
    groups = sorted(set.union(*(set(r['scores']) for r in windows)))
    def subset(batch, ci=False):
        return {key:pool(rows,ci) for key in groups
                if (rows:=[r['scores'][key] for r in batch if key in r['scores']])}
    pooled = subset(windows, True)
    eras = {d+'0s':subset([r for r in windows if r['origin'].startswith(d)])
            for d in ('200','201','202')}
    wins = sum(r['other_system']['change'][0]<0 for r in eras.values())
    checks = {k:all(x<0 for x in pooled[k]['change']) for k in PRIMARY}
    checks['domestic'] = max(pooled['domestic']['change'])<=.001
    checks['at_least_two_decades'] = wins>=2
    return dict(order=['log_loss','brier'], changes='league minus published',
                points_order=['actual','published','league'], checks=checks,
                passes=all(checks.values()), pooled=pooled, decades=eras,
                omissions={k:sum(r['omitted'].get(k,0) for r in windows)
                           for k in ('unverified_phase','absent_club')})


if __name__ == '__main__':
    data = json.loads((ROOT/'evidence/league-windows.json').read_text())
    out = evaluate(data)
    print(json.dumps(out, indent=2, allow_nan=False))
