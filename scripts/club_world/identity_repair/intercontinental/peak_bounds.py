"""Bound the evidence-adjusted peaks of eight named clubs over every eligible playing date."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import dijkstra

from ledger import HERE, ROOT, OUT, NEW, digest, write_json
from replay import CACHE, design
from regional_revision import RatingModel
from regional_multilevel import mean_fit
from active_reference import select_reference
from score_target import Z

CLUBS={'Boca Juniors':'argentina','River Plate':'argentina','Rosario Central':'argentina','Ferro Carril Oeste':'argentina',
       'Ajax':'netherlands','Kawasaki Frontale':'japan','Santos FC':'brazil','Al Ahly':'egypt'}
PAIRS=[('Boca Juniors','River Plate'),('Boca Juniors','Rosario Central'),('Boca Juniors','Ferro Carril Oeste'),
       ('River Plate','Rosario Central'),('River Plate','Ferro Carril Oeste'),('Rosario Central','Ferro Carril Oeste'),
       ('Ajax','Kawasaki Frontale'),('Santos FC','Al Ahly'),('Boca Juniors','Al Ahly'),('River Plate','Al Ahly')]
ORIGIN='2026-10-26'


def queries(a,clubs,x,model):
    nd,nc=a['node_day'],a['node_club']
    starts=np.r_[0,np.flatnonzero(np.diff(nc))+1]
    ends=np.r_[starts[1:],len(nd)]
    apps=np.bincount(a['home'],minlength=len(nd))+np.bincount(a['away'],minlength=len(nd))
    nodes=[];labels=[]
    for i,club in enumerate(clubs):
        if CLUBS.get(club[2])!=club[3]:continue
        valid=np.arange(starts[i],ends[i])[np.cumsum(apps[starts[i]:ends[i]])>=50]
        nodes.extend(valid);labels.extend([club[2]]*len(valid))
    nodes=np.asarray(nodes);labels=np.asarray(labels)
    assert set(labels)==set(CLUBS)
    targets=np.unique(nd[nodes])
    time_order=np.argsort(nd,kind='stable')
    all_days,begin=np.unique(nd[time_order],return_index=True)
    slices=np.r_[begin,len(time_order)]
    required=set(targets)
    last=np.full(len(starts),-1)
    ref_left=[];ref_right=[];fract=[];variances=[];ref_clubs=[]
    full=np.r_[0.,x[:model.n-1]]
    for i,day in enumerate(all_days):
        today=time_order[slices[i]:slices[i+1]];last[nc[today]]=today
        if day not in required:continue
        legal=np.flatnonzero((last>=0)&(nd[np.maximum(0,last)]>=day-550))
        l=last[legal];r=np.minimum(l+1,ends[legal]-1)
        f=np.where(r>l,(day-nd[l])/np.maximum(1,nd[r]-nd[l]),0.)
        values=full[l]+f*(full[r]-full[l])
        if model.grids:
            grid=model.grids[0]
            values+=grid.basis(legal,np.full(len(legal),day))@x[model.n-1:]
        _,elite=select_reference(legal,values)
        assert len(elite)==10
        j=np.searchsorted(legal,elite)
        ref_left.append(l[j]);ref_right.append(r[j]);fract.append(f[j])
        ref_clubs.append(elite)
        variances.append(float(np.sum(60.**2*(day-nd[l[j]])*(1.-f[j])/365.)/100.))
    idx=np.searchsorted(targets,nd[nodes])
    l=np.array(ref_left)[idx];r=np.array(ref_right)[idx];f=np.array(fract)[idx]
    n=len(nodes)
    row=np.arange(n)
    B=sparse.coo_matrix((np.r_[np.ones(n),(-(1.-f)/10.).ravel(),(-f/10.).ravel()],
                  (np.r_[row,np.repeat(row,10),np.repeat(row,10)],np.r_[nodes,l.ravel(),r.ravel()])),
                 shape=(n,len(nd))).tocsr()
    assert np.max(np.abs(B.sum(axis=1)))<1e-10
    B=B[:,1:];B.eliminate_zeros()
    if model.grids:
        grid=model.grids[0]
        elite=np.asarray(ref_clubs)
        ref_basis=grid.basis(elite.ravel(),np.repeat(targets,10))
        mean=sparse.csr_matrix((np.full(elite.size,.1),(np.repeat(np.arange(len(elite)),10),np.arange(elite.size))),
                               shape=(len(elite),elite.size))
        group_contrast=grid.basis(nc[nodes],nd[nodes])-(mean@ref_basis)[idx]
        B=sparse.hstack((B,group_contrast),format='csr')
    return B,labels,nd[nodes],np.asarray(variances)[idx],np.asarray(B@x)


def inverse_norm_bound(a,fisher,model):
    # The expected-information matrix dominates its grounded match and time-edge Laplacian.
    # A path of resistance d from a node to the fixed origin bounds its marginal variance.
    links=a['time_precision'];step=np.flatnonzero(links>0)
    h=np.r_[a['home'],step];aw=np.r_[a['away'],step+1]
    res=np.r_[1./fisher,1./links[step]]
    if model.grids:
        # Each unit-energy local time edge has a difference <= 1/sqrt(precision).
        # For a match the observed difference is the sum of local and group terms.
        # The OU prior alone bounds a cross-group difference by sqrt(2)*95.
        # Sum these bounds on a path, then square to bound the marginal variance.
        g=model.grids[0].group[model.clubs]
        res=np.sqrt(res)
        res[:len(fisher)]+=np.sqrt(2.)*95.*(g[a['home']]!=g[a['away']])
    n=len(a['node_day'])
    # If duplicate parallel edges have their resistances summed here, the resulting
    # distance is still an upper bound on the resistance of a single available path.
    graph=sparse.coo_matrix((np.r_[res,res],(np.r_[h,aw],np.r_[aw,h])),shape=(n,n)).tocsr()
    path=dijkstra(graph,directed=False,indices=0)
    if not np.isfinite(path).all():raise ValueError('Unconnected paths to the fixed origin')
    trace=(float(path@path)+model.grids[0].n*95.**2) if model.grids else float(path.sum())
    return trace*1.000001


def main(arm='independent'):
    a,keys,clubs,_=design('expanded',ORIGIN)
    cutoff=int(a['node_day'].max())
    if arm=='independent':
        m=RatingModel(a,{},cutoff)
    elif arm=='qualifiers':
        from datetime import date
        import duckdb
        from qualifiers import anchors
        from regional_local_entry import LocalEntryModel
        with duckdb.connect(str(NEW),read_only=True) as db:
            lookup=dict(db.execute('SELECT code,strength_region FROM clubs_for_rating').fetchall())
        labels=np.array([lookup[c[1]] for c in clubs])
        m=LocalEntryModel(a,{'confederation':np.unique(labels,return_inverse=True)[1]},cutoff)
        A,_=anchors(m,clubs,labels,date.fromisoformat(ORIGIN))
        m.P=(m.P+(2./250**2)*(A.T@A)).tocsr()
        m.P.eliminate_zeros()
    else:raise ValueError(arm)
    seed=CACHE/'latest-seed.npz'
    initial=np.zeros(m.dimension)
    if seed.exists():
        with np.load(seed) as z:
            _,s,d=np.intersect1d(z['keys'],keys,assume_unique=True,return_indices=True)
            tmp=np.zeros(len(keys));tmp[d]=z['x'][s];initial[:m.n-1]=tmp[1:]-tmp[0]
    regional_seed=CACHE/'seeds'/(ORIGIN+'-regional.npy')
    if arm=='qualifiers' and regional_seed.is_file():
        initial=np.load(regional_seed)
    x,hist,factor=mean_fit(m,initial,lambda *_:None)
    _,_,f=m.likelihood(x)
    norm_bound=inverse_norm_bound(a,f,m)
    B,names,days,bridge,mu=queries(a,clubs,x,m)
    raw=2000.+mu
    lv=bridge.copy()
    lower={n:-np.inf for n in CLUBS}
    chosen={n:None for n in CLUBS}
    solved=set();used=[]
    old={}
    with (ROOT/'results/candidate/historical-peaks.csv').open(encoding='utf-8-sig') as stream:
        for z in csv.DictReader(stream):
            if CLUBS.get(z['name'])==z['country']:old[z['name']]=z['date']
    def pivot(i):
        if i in solved:return
        b=B.getrow(i).toarray().ravel()
        u,_,relative=factor.solve(b,tol=1e-8)
        Ju=factor.J@u
        energy=float(u@Ju)
        rhs=float(b@u)
        error=float(np.linalg.norm(b-Ju))
        assert energy>0. and relative<1.e-6
        # This variational lower bound for every comparison holds for any test vector u.
        implied=np.square(B@u)/energy
        lv[:]=np.maximum(lv,bridge+np.maximum(0.,implied*(1.-1e-9)-1e-8))
        upper=bridge[i]+2.*rhs-energy+norm_bound*error**2
        upper=upper*(1.+1e-9)+1e-8
        if upper+1e-6<lv[i]:raise ArithmeticError('Inconsistent variance bounds')
        score=float(raw[i]-Z*np.sqrt(upper))
        name=names[i];date=str(np.datetime64(int(days[i]),'D'))
        if upper<=145.**2 and score>lower[name]:
            lower[name]=score;chosen[name]=date
        solved.add(i)
        used.append(dict(club=name,date=date,lower_score=score,sd_upper=float(np.sqrt(upper)),sd_lower=float(np.sqrt(lv[i])),residual=relative))
    for name in CLUBS:
        d=int(np.datetime64(old[name]).astype(int))
        i=np.flatnonzero((names==name)&(days==d))
        if i.size:pivot(int(i[0]))
    def table():
        upper=np.where(lv<=145.**2,raw-Z*np.sqrt(lv),-np.inf)
        positions={n:int(np.flatnonzero(names==n)[np.argmax(upper[names==n])]) for n in CLUBS}
        return upper,positions
    for it in range(72):
        upper,positions=table()
        unresolved=[(h,l) for h,l in PAIRS if lower[h]<=upper[positions[l]]+.001 and lower[l]<=upper[positions[h]]+.001]
        if not unresolved:break
        targets={k for pair in unresolved for k in pair}
        options=[i for k in targets for i in [positions[k]] if i not in solved]
        if not options:break
        pivot(max(options,key=lambda i:upper[i]-lower[names[i]]))
    upper,positions=table()
    checks={n:dict(playing_dates=int((names==n).sum()),lower=float(lower[n]),upper=float(upper[i]),known_date=chosen[n]) for n,i in positions.items()}
    pairs=[]
    for h,l in PAIRS:
        forward=float(lower[h]-upper[positions[l]])
        reverse=float(lower[l]-upper[positions[h]])
        winner=h if forward>.001 else l if reverse>.001 else None
        pairs.append(dict(higher=h,lower=l,minimum_score_gap=forward,established=forward>.001,
                          reverse_minimum_gap=reverse,established_higher=winner))
    factor.close()
    result=dict(arm=arm,database=digest(NEW),source=digest(HERE/'peak_bounds.py'),as_of='2026-10-25',training_matches=len(a['home']),minimum_matches=50,
                maximum_contrast_sd=145.,top_reference=10,confidence_multiplier=Z,norm_upper_bound=norm_bound,
                mean_convergence=hist[-1],clubs=checks,comparisons=pairs,pivots=used)
    name='historical-peak-bounds.json' if arm=='independent' else 'qualifiers/historical-peak-bounds.json'
    write_json(OUT/name,result)
    print('Peaks',checks,pairs,'direct solves',len(used),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('arm',nargs='?',default='independent',choices=['independent','qualifiers'])
    main(parser.parse_args().arm)
