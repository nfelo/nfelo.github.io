"""Reproduce the two primary forward comparisons from the archived pre-event club contrasts."""
import csv
import json
from pathlib import Path
import numpy as np
from region_fit import estimate,change,probabilities

ROOT=Path(__file__).resolve().parent/'evidence'


def main():
    rows=json.loads((ROOT/'calibration-history.json').read_text())
    decision=json.loads((ROOT/'decision.json').read_text())
    with (ROOT/'calibration-matches.csv').open(encoding='utf-8',newline='') as f:
        labels={r['match_id']:r['population'] for r in csv.DictReader(f)}
    if len(labels)!=len(rows) or len({r['match_id'] for r in rows})!=len(rows):raise ValueError('Forecast label mismatch')
    for origin in sorted({r['origin'] for r in rows}):
        games=[r for r in rows if r['origin']==origin]
        o,c,_=estimate(rows,origin)
        d,v=change([r['home_region'] for r in games],[r['away_region'] for r in games],o,c)
        means=np.array([r['mean'] for r in games]);var=np.array([r['variance'] for r in games])
        base=probabilities(means,var,96);regional=probabilities(means+d,var+v,80)
        for r,p,q in zip(games,base,regional):r['models']=(p,q)
    groups={'FIFA 2014 onward':[r for r in rows if r['origin']>='2014-01-01' and r['competition'] in ('FIFA Club World Cup','FIFA Intercontinental Cup')],
            '2025 intercontinental groups':[r for r in rows if labels[r['match_id']]=='2025 groups']}
    result={}
    for name,games in groups.items():
        y=np.array([r['outcome'] for r in games]);metrics={}
        for i,k in enumerate(('baseline','candidate')):
            p=np.array([r['models'][i] for r in games])
            scores=[float(-np.log(p[np.arange(len(y)),y]).mean()),float(((p-np.eye(3)[y])**2).sum(axis=1).mean())]
            if not np.allclose(scores,decision['pools'][name][k],atol=2e-8,rtol=0):raise ValueError(('Scores differ',name,k,scores))
            metrics[k]=scores
        result[name]=dict(matches=len(y),**metrics)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
