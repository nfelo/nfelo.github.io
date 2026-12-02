"""Compare the last available date at the same eligibility cut and quantify selected neutral pairs."""
import argparse
import csv
import json
from math import sqrt

import numpy as np
from scipy.special import ndtr

from ledger import HERE, OUT, write_json, digest
from replay import ARMS, CACHE, design, integrate
from regional_multilevel import mean_fit
from regional_revision import RatingModel

CUTOFF='2026-10-25'
ORIGIN='2026-10-26'
PAIRS=[('Boca Juniors','Brighton & Hove Albion'),('Flamengo','Brighton & Hove Albion'),
       ('Boca Juniors','River Plate'),('Al Ahly','Ajax'),('Kawasaki Frontale','Ajax')]
COUNTRIES={'Boca Juniors':'argentina','Brighton & Hove Albion':'england','Flamengo':'brazil','River Plate':'argentina',
           'Al Ahly':'egypt','Ajax':'netherlands','Kawasaki Frontale':'japan'}


def fit(arm):
    final=OUT/(arm+'-latest.json')
    signature=[digest(HERE/'standings.py'),digest(HERE/'replay.py'),json.loads((CACHE/arm/'info.json').read_text())['source'],CUTOFF]
    if final.is_file():
        if json.loads(final.read_text())['signature']!=signature:raise ValueError('Different latest snapshot')
        return
    a,keys,clubs,_=design(arm,ORIGIN)
    cut=int(np.datetime64(CUTOFF).astype(int))
    m=RatingModel(a,{},cut)
    assert a['node_day'].max()==cut
    initial=np.zeros(m.dimension)
    seed=CACHE/'latest-seed.npz'
    if arm=='expanded' and seed.is_file():
        with np.load(seed) as z:
            common,src,dst=np.intersect1d(z['keys'],keys,assume_unique=True,return_indices=True)
            x0=np.zeros(len(keys));x0[dst]=z['x'][src];initial=x0[1:]-x0[0]
    x,hist,factor=mean_fit(m,initial,lambda *_:None)
    if arm=='previous':np.savez(seed,keys=keys,x=np.r_[0.,x])
    last=np.r_[np.flatnonzero(np.diff(m.clubs)),m.n-1]
    n=np.bincount(m.clubs[a['home']],minlength=len(clubs))+np.bincount(m.clubs[a['away']],minlength=len(clubs))
    eligible=np.flatnonzero((m.days[last]>=cut-550)&(n>=50))
    total=np.r_[0.,x]
    mu=total[last]
    order=eligible[np.lexsort((eligible,-mu[eligible]))]
    # Subtracting the mean of the same date's top ten changes no rank and removes the free origin.
    ref=float(mu[order[:10]].mean())
    ranks={clubs[k][1]:dict(rank=j,name=clubs[k][2],country=clubs[k][3],games=int(n[k]),
                               points_vs_top10_mean=float(mu[k]-ref),last_date=str(np.datetime64(int(m.days[last[k]]),'D')))
           for j,k in enumerate(order,1)}
    ids={(r[2],r[3]):i for i,r in enumerate(clubs)}
    contrasts=[]
    for lhs,rhs in PAIRS:
        h,aw=[last[ids[(name,COUNTRIES[name])]] for name in (lhs,rhs)]
        mean=float(total[h]-total[aw])
        b=np.zeros(m.dimension)
        if h:b[h-1]=1.
        if aw:b[aw-1]=-1.
        u,_,res=factor.solve(b,tol=2e-7)
        var=float(b@u+60.**2*((cut-m.days[h])+(cut-m.days[aw]))/365.)
        assert var>0 and res<1.e-6
        sd=sqrt(var)
        p=integrate(mean,var,128)
        contrasts.append(dict(club=lhs,opponent=rhs,elo_difference=mean,sd=sd,conditional_95=[mean-1.959964*sd,mean+1.959964*sd],
                              chance_stronger=float(ndtr(mean/sd)),neutral_wdl=p.tolist(),residual=res))
    factor.close()
    write_json(final,dict(signature=signature,cutoff=CUTOFF,eligible=len(eligible),training_matches=len(a['home']),convergence=hist[-1],
                          comparisons=contrasts,ranks=ranks))
    print('Latest',arm,len(eligible),flush=True)


def export():
    previous,expanded=[json.loads((OUT/(arm+'-latest.json')).read_text()) for arm in ARMS]
    fields=['as_of','code','club','country','previous_rank','expanded_rank','previous_points_vs_top10','expanded_points_vs_top10',
            'previous_games','expanded_games','last_date']
    with (OUT/'dated-world-ranks.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        before,after=previous['ranks'],expanded['ranks']
        for k in sorted(set(before)|set(after),key=lambda k:(after.get(k,{}).get('rank',1e9),k)):
            b=before.get(k,{});a=after.get(k,{})
            entry=a or b
            w.writerow(dict(as_of=CUTOFF,code=k,club=entry['name'],country=entry['country'],
                            previous_rank=b.get('rank'),expanded_rank=a.get('rank'),
                            previous_points_vs_top10=b.get('points_vs_top10_mean'),expanded_points_vs_top10=a.get('points_vs_top10_mean'),
                            previous_games=b.get('games'),expanded_games=a.get('games'),last_date=entry['last_date']))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('job',choices=['previous','expanded','export'])
    job=parser.parse_args().job
    if job=='export':export()
    else:fit(job)
