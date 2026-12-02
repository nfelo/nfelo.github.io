"""Assess a symmetric prior on the strengths of previously qualified world competitors."""
import argparse
import csv
import json
from datetime import date,timedelta

import duckdb
import numpy as np
from scipy import sparse

from ledger import HERE,NEW,OUT,digest,write_json
from replay import CACHE,TRACK,design,integrate
from regional_local_entry import LocalEntryModel
from regional_multilevel import mean_fit
from standings import PAIRS,COUNTRIES

DEST=OUT/'qualifiers'
LABELS=('regional','qualifiers')
PROTOCOL=HERE/'QUALIFIERS.md'
RANGE=(1968,2050,8)
LATEST='2026-10-26'


def day_number(day):
    return int(np.datetime64(day,'D').astype(int))


def anchors(model,clubs,labels,through):
    with duckdb.connect(str(NEW),read_only=True) as db:
        world=db.execute("""SELECT m.day, h.code, a.code FROM matches m JOIN clubs h ON m.home=h.club
                JOIN clubs a ON m.away=a.club WHERE m.day<? AND m.competition IN
                ('FIFA Club World Cup','Intercontinental Cup','FIFA Intercontinental Cup') ORDER BY m.day,m.match_id""",
                [through.isoformat()]).fetchall()
    ids={r[1]:i for i,r in enumerate(clubs)}
    end=np.r_[np.flatnonzero(np.diff(model.clubs))+1,model.n]
    start=np.r_[0,end[:-1]]
    plays=np.bincount(model.a['home'],minlength=model.n)+np.bincount(model.a['away'],minlength=model.n)
    cp=np.r_[0,np.cumsum(plays)]
    rows=[];metadata=[]
    for year in range(*RANGE):
        ref=date(year,1,1)
        if ref>=through:break
        begin=date(year-8,1,1)
        names={code for d,h,a in world if begin<=d<ref for code in (h,a)}
        obs={}
        for name in sorted(names):
            k=ids.get(name)
            if k is None:continue
            days=model.days[start[k]:end[k]]
            j=start[k]+np.searchsorted(days,day_number(ref),side='left')-1
            if j<start[k] or model.days[j]<day_number(ref)-550 or cp[j+1]-cp[start[k]]<50:continue
            obs.setdefault(str(labels[k]),[]).append((j,name))
        if len(obs)<2:continue
        reports={}
        regional_rows=[]
        for region,nodes in sorted(obs.items()):
            used=np.array([i for i,_ in nodes]);n=len(used)
            data=np.repeat(1./n,n)
            club_row=sparse.csr_matrix((data,(np.zeros(n,int),used)),shape=(1,model.n))[:,1:]
            weights=sparse.csr_matrix(data[None,:])
            gr=model.grids[0].basis(model.clubs[used],model.days[used])
            regional_rows.append(sparse.hstack((club_row,weights@gr),format='csr'))
            reports[region]=[dict(code=name,last_date=str(np.datetime64(int(model.days[j]),'D'))) for j,name in nodes]
        levels=sparse.vstack(regional_rows,format='csr')
        n=levels.shape[0]
        center=sparse.csr_matrix(np.eye(n)-np.ones((n,n))/n)
        rows.append(center@levels)
        metadata.append(dict(landmark=ref.isoformat(),regions=reports))
    if rows:
        A=sparse.vstack(rows,format='csr')
    else:A=sparse.csr_matrix((0,model.dimension))
    return A,metadata


def fit(arm,origin):
    assert arm in LABELS
    info=json.loads((OUT/'fixture-manifest.json').read_text())
    fixtures=[] if origin==LATEST else info['origins'][origin]
    cut=day_number(origin)-1
    horizon=max([cut]+[day_number(f['day']) for f in fixtures])
    folder=DEST/origin
    folder.mkdir(parents=True,exist_ok=True)
    out=folder/(arm+'.json')
    signature=[digest(PROTOCOL),digest(HERE/'qualifiers.py'),digest(HERE/'replay.py'),digest(OUT/'fixture-manifest.json'),digest(NEW)]
    if out.exists():
        if json.loads(out.read_text())['signature']!=signature:raise ValueError('Stale qualifier fit')
        return
    arrays,keys,clubs,_=design('expanded',origin)
    with duckdb.connect(str(NEW),read_only=True) as db:
        region=dict(db.execute('SELECT code,strength_region FROM clubs_for_rating').fetchall())
    labels=np.array([region[c[1]] for c in clubs])
    names,groups=np.unique(labels,return_inverse=True)
    model=LocalEntryModel(arrays,{'confederation':groups},horizon)
    A,references=anchors(model,clubs,labels,date.fromisoformat(origin))
    if arm=='qualifiers':
        model.P=(model.P+(2./250**2)*(A.T@A)).tocsr()
        model.P.eliminate_zeros()
    seed=CACHE/'seeds'/(origin+'.npz') if origin!=LATEST else CACHE/'latest-seed.npz'
    own=CACHE/'seeds'/(origin+'-regional.npy')
    x0=np.zeros(model.dimension)
    if arm=='qualifiers' and own.is_file():
        x0=np.load(own)
    elif seed.is_file():
        with np.load(seed) as z:
            _,s,d=np.intersect1d(z['keys'],keys,assume_unique=True,return_indices=True)
            local=np.zeros(len(keys));local[d]=z['x'][s]
            x0[:model.n-1]=local[1:]-local[0]
    x,history,factor=mean_fit(model,x0,lambda *_:None)
    if arm=='regional':np.save(own,x)
    ids={c[1]:i for i,c in enumerate(clubs)}
    last=np.r_[np.flatnonzero(np.diff(model.clubs)),model.n-1]
    ng=model.grids[0]
    total=np.r_[0.,x[:model.n-1]][last]+ng.basis(np.arange(len(clubs)),np.full(len(clubs),cut))@x[model.n-1:]
    counts=np.bincount(model.clubs[arrays['home']],minlength=len(clubs))+np.bincount(model.clubs[arrays['away']],minlength=len(clubs))
    active=np.flatnonzero((model.days[last]>=cut-550)&(counts>=50))
    sorted_clubs=active[np.lexsort((active,-total[active]))]
    ranks={clubs[k][1]:dict(name=clubs[k][2],country=clubs[k][3],rank=j) for j,k in enumerate(sorted_clubs,1)}
    keep_all=origin==LATEST
    if not keep_all:ranks={k:r for k,r in ranks.items() if (r['country'],r['name']) in TRACK}
    def forecast(home,away,when,advantage):
        h,a=last[home],last[away]
        c=model.contrasts(np.array([h]),np.array([a]),np.array([when]))
        b=c.toarray().ravel()
        u,_,res=factor.solve(b,tol=2.e-7)
        variance=float(b@u+60.**2*((when-model.days[h])+(when-model.days[a]))/365.)
        mean=float((c@x)[0]+advantage)
        p=integrate(mean,variance,128)
        assert variance>0 and res<1e-6 and min(p)>0 and abs(sum(p)-1)<1e-10 and np.max(abs(p-integrate(mean,variance,64)))<1e-5
        return dict(mean=mean,variance=variance,probabilities=p.tolist(),residual=res)
    rows=[]
    for f in fixtures:
        rows.append(dict(**f,**forecast(ids[f['home_code']],ids[f['away_code']],day_number(f['day']),f['advantage'])))
    pairs=[]
    if keep_all:
        lookup={(r[2],r[3]):i for i,r in enumerate(clubs)}
        for l,r in PAIRS:
            pairs.append(dict(home=l,away=r,**forecast(lookup[(l,COUNTRIES[l])],lookup[(r,COUNTRIES[r])],cut,0)))
    factor.close()
    write_json(out,dict(arm=arm,origin=origin,through=str(date.fromisoformat(origin)-timedelta(days=1)),signature=signature,
         training_matches=len(arrays['home']),training_clubs=len(clubs),eligible=len(active),ranks=ranks,pairs=pairs,
         references=references,reference_residuals=(A@x).tolist(),rows=rows,convergence=history[-1]))
    print('Complete',arm,origin,len(rows),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('arm',choices=LABELS);p.add_argument('origin')
    args=p.parse_args();fit(args.arm,args.origin)
