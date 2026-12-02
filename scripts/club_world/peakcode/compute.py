"""Fit the archived independent-club model and evaluate each playing date against its contemporaries."""
import hashlib
import json
import os
from pathlib import Path
import numpy as np
from active_reference import select_reference
from era_contrasts import DateCohorts
from ledger import digest, NEW
from match_network import ledger_games, members, support, WINDOW
from regional_revision import RatingModel
from regional_multilevel import ThreeLevel, mean_fit
from replay import cache, design, CACHE

DRAWS=128
SEED=29112026
ROOT=Path(__file__).resolve().parents[1]
def save(path,**items):
    tmp=path.with_suffix('.tmp.npz')
    np.savez(tmp,**items)
    os.replace(tmp,path)

def json_write(path,data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf-8')
    os.replace(tmp,path)

def sourcekey():
    files=['peakcode/compute.py','peakcode/match_network.c','peakcode/match_network.py','identity_repair/regional_revision.py','identity_repair/regional_multilevel.py','identity_repair/era_contrasts.py','identity_repair/active_reference.py','identity_repair/intercontinental/replay.py','nfelo_review/club_network_research/base/grouped-730.json']
    return hashlib.sha256(''.join(digest(ROOT/f) for f in files).encode()).hexdigest()

def inputs(through):
    checksum=digest(NEW)
    info=CACHE/'expanded/info.json'
    if not info.exists() or json.loads(info.read_text())['source']!=checksum:cache('expanded')
    origin=str(np.datetime64(through,'D')+np.timedelta64(1,'D'))
    arrays,keys,clubs,_=design('expanded',origin)
    stamp=hashlib.sha256((checksum+through+sourcekey()).encode()).hexdigest()
    return arrays,keys,clubs,stamp

def fitted(through,work):
    a,keys,clubs,stamp=inputs(through)
    model=RatingModel(a,{},int(a['node_day'].max()))
    path=work/'fitted.npz'
    if path.exists():
        with np.load(path) as data:
            if str(data['signature'])!=stamp:raise ValueError('Use a fresh work directory after changing input or model')
            x=data['x']
        curvature=model.likelihood(x)[2]
        solver=ThreeLevel(model.precision(curvature),model)
    else:
        x,history,solver=mean_fit(model,np.zeros(model.dimension),lambda *_:None)
        save(path,signature=stamp,x=x,objective=history[-1]['objective'])
        curvature=model.likelihood(x)[2]
    return a,clubs,stamp,model,x,curvature,solver

def references(nd,nc,full,days,scope):
    order=np.argsort(nd,kind='stable')
    first=np.searchsorted(nd[order],days)
    end=np.r_[first[1:],len(order)]
    last=np.r_[np.flatnonzero(np.diff(nc)),len(nc)-1]
    seen=np.full(len(last),-1,dtype=np.int32)
    elites=np.full((len(days),10),-1,dtype=np.int32)
    for j,d in enumerate(days):
        today=order[first[j]:end[j]]
        seen[nc[today]]=today
        if not scope[j].any():continue
        active=np.flatnonzero((seen>=0)&(nd[np.maximum(seen,0)]>=d-550))
        active=active[members(scope[j],active)]
        if len(active)<10:continue
        left=seen[active];right=np.minimum(left+1,last[active])
        f=np.where(right>left,(d-nd[left])/np.maximum(1,nd[right]-nd[left]),0.)
        _,elites[j]=select_reference(active,full[left]+f*(full[right]-full[left]))
    return DateCohorts(nd,nc,days,elites)

def noise(model,curv,rng):
    b=model.X.T@(np.sqrt(curv)*rng.standard_normal(len(curv)))
    d=np.sqrt(model.a['time_precision'])*rng.standard_normal(model.n-1)
    b+=d-np.r_[d[1:],0.]
    b+=model.entry.T@(np.sqrt(2.)/250.*rng.standard_normal(model.entry.shape[0]))
    return b

def states(through,work):
    a,clubs,stamp,m,x,curv,solver=fitted(through,work)
    try:
        nd,nc=m.days,m.clubs
        days=np.unique(nd)
        games=ledger_games(NEW,clubs,through)
        if len(games[0])!=len(a['home']):raise ValueError('Peak and rating match networks differ')
        scope=support(work,len(clubs),days,*games)
        full=np.r_[0.,x];co=references(nd,nc,full,days,scope)
        idx=np.searchsorted(co.days,nd)
        mu=full-co.baseline(full)[idx];bridge=co.bridge_variance[idx]
        supported=((scope[idx,nc>>3]>>(nc&7))&1).astype(bool)
        mu[~supported]=np.nan
        supported_days=days[co.valid]
        json_write(work/'scope.json',dict(window_days=WINDOW,comparison_days=len(supported_days),
                   first_comparison_date=str(np.datetime64(int(supported_days[0]),'D')) if len(supported_days) else None,
                   supported_club_dates=int(np.isfinite(mu).sum()),total_club_dates=len(nd)))
        count=np.cumsum(np.bincount(a['home'],minlength=m.n)+np.bincount(a['away'],minlength=m.n))
        count-=np.r_[0,count[co.starts[1:]-1]][nc]
        save(work/'means.npz',mean=mu,days=nd,club=nc,count=count,dates=co.days,elite=co.cohorts,
             teams=np.array([[c[1],c[2],c[3]] for c in clubs]),signature=stamp)
        last=co.ends-1
        end_mean=np.r_[0.,x][last]
        sampled=np.zeros((DRAWS,len(last)),dtype=np.float32)
        halves=np.zeros((2,m.n));done=0;ck=work/'draws.npz'
        if ck.exists():
            with np.load(ck) as z:
                if str(z['signature'])!=stamp:raise ValueError('Draws differ from current fit')
                halves=z['halves'];done=int(z['done']);sampled=z['sampled']
        for j in range(done,DRAWS):
            rng=np.random.default_rng(np.random.SeedSequence([SEED,j]))
            v,_,_=solver.solve(noise(m,curv,rng),tol=7e-8)
            full=np.r_[0.,v]
            sampled[j]=full[last]
            delta=full-co.baseline(full)[idx]
            halves[j//64]+=np.nan_to_num(delta)**2
            if (j+1)%16==0:
                save(ck,signature=stamp,halves=halves,done=j+1,sampled=sampled)
                print('Draws',j+1,flush=True)
        save(work/'current.npz',signature=stamp,through=through,
             teams=np.asarray([[c[1],c[2],c[3]] for c in clubs]),mean=end_mean,
             first_day=nd[co.starts],last_day=nd[last],matches=count[last],draws=sampled)
        save(work/'deviations.npz',signature=stamp,sd=np.sqrt(halves.sum(axis=0)/DRAWS+bridge),
             half_sd=np.sqrt(halves/64.+bridge),bridge=bridge)
    finally:solver.close()

if __name__=='__main__':
    import sys
    work=Path(sys.argv[2]);work.mkdir(exist_ok=True,parents=True)
    states(sys.argv[1],work)
