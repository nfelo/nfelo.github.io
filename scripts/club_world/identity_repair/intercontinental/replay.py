"""Fit identical independent-club models to dated prefixes and forecast held-out cup fixtures."""
import argparse
import csv
import json
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from ledger import HERE, ROOT, OUT, OLD, NEW, digest, write_json
from regional_multilevel import mean_fit
from regional_revision import RatingModel
from temporal_shared_primary_exact import integrate

CACHE = OUT / 'work'
ARMS = {'previous':OLD, 'expanded':NEW}
CONFIG = json.loads((ROOT.parent / 'nfelo_review/club_network_research/base/grouped-730.json').read_text())
KIND_WEIGHTS = CONFIG['competition_weights']
TRACK = {('argentina',n) for n in ['Boca Juniors','River Plate','Rosario Central','Ferro Carril Oeste']} | {
        ('brazil','Flamengo'),('england','Arsenal FC'),('england','Brighton & Hove Albion'),('egypt','Al Ahly'),
        ('japan','Kawasaki Frontale'),('new-zealand','Auckland City'),('netherlands','Ajax')}


def manifest():
    previous = json.loads((ROOT / 'results/reviewed-regional/2025-scores.json').read_text())['rows']
    summer = {r['match_id']:r['population'] for r in previous}
    with duckdb.connect(str(NEW),read_only=True) as db:
        games = db.execute("""SELECT m.match_id, m.day::VARCHAR,h.code,a.code,h.name,a.name,h.country,a.country,
                      h.strength_region,a.strength_region,m.signed_home_advantage,c.competition_series,c.edition
                      FROM cup_matches_for_rating m JOIN clubs_for_rating h ON h.club=m.home
                      JOIN clubs_for_rating a ON a.club=m.away LEFT JOIN reviewed_cup_scores c USING(match_id)
                      WHERE (c.competition_series='classic' AND c.edition>=1980) OR c.competition_series='fifa_ic'
                      OR m.match_id IN (SELECT unnest(?)) ORDER BY m.day,m.match_id""",[list(summer)]).fetchall()
    by = {}
    keys = ('match_id','day','home_code','away_code','home','away','home_country','away_country',
            'home_region','away_region','advantage')
    for g in games:
        r = dict(zip(keys,g[:11]))
        series,edition = g[11:]
        if series=='classic':
            origin=r['day']
            pop='Japan finals'
        elif series=='fifa_ic':
            origin={2024:'2024-09-22',2025:'2025-09-14'}[edition]
            pop='FIFA Intercontinental Cup'
        else:
            origin='2025-06-14'
            pop={'tournament':'2025 groups','knockout':'2025 knockouts'}[summer[r['match_id']]]
            edition=2025
        r.update(population=pop,edition=edition)
        by.setdefault(origin,[]).append(r)
    assert len(by)==28 and sum(map(len,by.values()))==87
    for arm,path in ARMS.items():
        with duckdb.connect(str(path),read_only=True) as db:
            for origin,fixtures in by.items():
                n=db.execute("SELECT count(*) FROM matches WHERE day<? AND match_id IN (SELECT unnest(?))",
                             [origin,[f['match_id'] for f in fixtures]]).fetchone()[0]
                if n:raise ValueError(('Held-out outcome in training prefix',arm,origin))
    write_json(OUT/'fixture-manifest.json',dict(protocol=digest(HERE/'EXPERIMENT.md'),origins=by))
    return by


def cache(arm):
    folder=CACHE/arm
    folder.mkdir(exist_ok=True,parents=True)
    path=ARMS[arm]
    with duckdb.connect(str(path),read_only=True) as db:
        db.execute('SET threads=2')
        clubs=db.execute('SELECT club,code,name,country FROM clubs ORDER BY club').fetchall()
        assert [r[0] for r in clubs]==list(range(len(clubs)))
        expanded=arm=='expanded'
        table='cup_matches_for_rating' if expanded else 'match_results_for_rating'
        adv='signed_home_advantage' if expanded else "CASE WHEN neutral OR kind='global' THEN 0 WHEN cross_border THEN 80 ELSE 45 END"
        weights='CASE kind '+' '.join("WHEN '"+k+"' THEN "+str(v) for k,v in KIND_WEIGHTS.items())+' ELSE 1.0 END'
        raw=db.execute(f"""SELECT day,home,away,rating_outcome AS outcome,({adv})::SMALLINT AS advantage,
                         ({weights})::DOUBLE AS weights FROM {table} ORDER BY day,match_id""").fetchnumpy()
    raw['day']=raw['day'].astype('datetime64[D]').astype(np.int32)
    for k,v in raw.items():
        np.save(folder/(k+'.npy'),np.asarray(v))
    write_json(folder/'info.json',dict(source=digest(path),clubs=clubs))


def design(arm,origin):
    folder=CACHE/arm
    md=json.loads((folder/'info.json').read_text())
    days=np.load(folder/'day.npy',mmap_mode='r')
    date_int=int(np.datetime64(origin,'D').astype(int))
    stop=int(np.searchsorted(days,date_int))
    def read(k):
        return np.load(folder/(k+'.npy'),mmap_mode='r')[:stop]
    h,a=read('home'),read('away')
    n=len(md['clubs'])
    graph=coo_matrix((np.ones(len(h),dtype=np.int8),(h,a)),shape=(n,n)).tocsr()
    _,labels=connected_components(graph,directed=False)
    largest=np.bincount(labels[h]).argmax()
    take=labels[h]==largest
    assert np.array_equal(take,labels[a]==largest)
    h,a,ds=np.asarray(h[take]),np.asarray(a[take]),np.asarray(days[:stop][take])
    clubs=np.unique(np.r_[h,a])
    remap=np.full(n,-1,dtype=np.int32)
    remap[clubs]=np.arange(len(clubs))
    h,a=remap[h],remap[a]
    # Stable keys also allow the previous fitted mean to seed the expanded solve.
    stride=100000
    lo=-50000
    assert ds.min()>=lo and ds.max()-lo<stride
    hkeys=clubs[h].astype(np.int64)*stride+ds-lo
    akeys=clubs[a].astype(np.int64)*stride+ds-lo
    keys=np.unique(np.r_[hkeys,akeys])
    node_club=remap[keys//stride]
    node_day=(keys%stride+lo).astype(np.int32)
    same=np.diff(node_club)==0
    dt=np.diff(node_day)
    assert np.all(dt[same]>0) and node_day.max()<date_int
    precision=np.zeros(len(keys)-1)
    precision[same]=365./(60.**2*dt[same])
    arrays=dict(home=np.searchsorted(keys,hkeys).astype(np.int32),away=np.searchsorted(keys,akeys).astype(np.int32),
                node_day=node_day,node_club=node_club,time_precision=precision,advantage=read('advantage')[take].astype(float),
                weights=read('weights')[take],outcome=read('outcome')[take].astype(np.int8))
    return arrays,keys,[md['clubs'][i] for i in clubs],md['source']


def last_ranks(m,x,clubs,cut):
    last=np.r_[np.flatnonzero(np.diff(m.clubs)),m.n-1]
    a=m.a
    count=np.bincount(m.clubs[a['home']],minlength=len(clubs))+np.bincount(m.clubs[a['away']],minlength=len(clubs))
    idx=np.flatnonzero((m.days[last]>=cut-550)&(count>=50))
    totals=np.r_[0.,x][last]
    order=idx[np.lexsort((idx,-totals[idx]))]
    return dict(eligible=len(idx),english_in_top_20=sum(clubs[k][3]=='england' for k in order[:20]),
                tracked={clubs[k][2]:j for j,k in enumerate(order,1) if (clubs[k][3],clubs[k][2]) in TRACK})


def previous_summer(fixtures):
    path=ROOT/'results/reviewed-regional/2025-06-14/independent.json'
    packet=json.loads(path.read_text())
    assert packet['data']==digest(OLD) and packet['origin']=='2025-06-14'
    results={r['match_id']:r for r in packet['rows']}
    rows=[]
    for f in fixtures:
        r=results[f['match_id']]
        assert (r['day'],r['home_code'],r['away_code'])==(f['day'],f['home_code'],f['away_code'])
        mean=r['mean']+f['advantage']-r['advantage']
        p=integrate(mean,r['variance'],128)
        rows.append(dict(**f,mean=mean,variance=r['variance'],probabilities=p.tolist(),residual=r['residual']))
    rank=json.loads((ROOT/'results/reviewed-regional/june-2025-mean-ranks.json').read_text())
    s=rank['arms']['independent']
    return rows,dict(eligible=rank['eligible'],english_in_top_20=s['english_in_top20'],tracked={r['name']:r['rank'] for r in s['tracked']}),packet


def run(arm,origin):
    info=json.loads((OUT/'fixture-manifest.json').read_text())
    fixtures=info['origins'][origin]
    out=OUT/'forecasts'/origin/(arm+'.json')
    out.parent.mkdir(parents=True,exist_ok=True)
    signature=[digest(HERE/'replay.py'),info['protocol'],digest(OUT/'fixture-manifest.json'),json.loads((CACHE/arm/'info.json').read_text())['source']]
    if out.exists():
        if json.loads(out.read_text())['signature']!=signature:raise ValueError(('Stale forecast',out))
        return
    if arm=='previous' and origin=='2025-06-14':
        rows,ranks,packet=previous_summer(fixtures)
        write_json(out,dict(signature=signature,arm=arm,origin=origin,training_matches=packet['training_matches'],ranks=ranks,
                            rows=rows,convergence=packet['convergence'],source_packet=digest(ROOT/'results/reviewed-regional/2025-06-14/independent.json')))
        return
    arrays,keys,clubs,dbhash=design(arm,origin)
    m=RatingModel(arrays,{},max(int(np.datetime64(f['day']).astype(int)) for f in fixtures))
    ix={v[1]:i for i,v in enumerate(clubs)}
    last=np.r_[np.flatnonzero(np.diff(m.clubs)),m.n-1]
    init=np.zeros(m.dimension)
    state_dir=CACHE/'seeds'
    state_dir.mkdir(parents=True,exist_ok=True)
    seed=state_dir/(origin+'.npz')
    if arm=='expanded' and seed.is_file():
        with np.load(seed) as z:
            common,src,dst=np.intersect1d(z['keys'],keys,assume_unique=True,return_indices=True)
            if common.size:
                x0=np.zeros(len(keys));x0[dst]=z['x'][src];init=x0[1:]-x0[0]
    x,steps,factor=mean_fit(m,init,lambda *_:None)
    if arm=='previous':
        np.savez(seed,keys=keys,x=np.r_[0.,x])
    cut=int(np.datetime64(origin).astype(int))-1
    ranks=last_ranks(m,x,clubs,cut)
    rows=[]
    for f in fixtures:
        if f['home_code'] not in ix or f['away_code'] not in ix:
            rows.append(dict(**f,probabilities=None,missing=[f[s+'_code'] for s in ('home','away') if f[s+'_code'] not in ix]))
            continue
        h,a=(last[ix[f[k+'_code']]] for k in ('home','away'))
        day=int(np.datetime64(f['day']).astype(int))
        C=m.contrasts(np.array([h]),np.array([a]),np.array([day]))
        b=C.toarray().ravel()
        u,_,res=factor.solve(b,tol=2.e-7)
        var=float(b@u+60.**2*((day-m.days[h])+(day-m.days[a]))/365.)
        mean=float((C@x)[0]+f['advantage'])
        p=integrate(mean,var,128)
        err=float(np.max(np.abs(p-integrate(mean,var,64))))
        if not (var>0 and res<1e-6 and err<1e-5 and min(p)>0 and abs(sum(p)-1)<1e-10):
            raise ArithmeticError('Invalid WDL distribution')
        rows.append(dict(**f,mean=mean,variance=var,probabilities=p.tolist(),residual=res))
    factor.close()
    write_json(out,dict(signature=signature,arm=arm,origin=origin,training_matches=len(arrays['home']),
                        training_clubs=len(clubs),through=str(date.fromisoformat(origin)-timedelta(days=1)),
                        ranks=ranks,convergence=steps[-1],rows=rows))
    print('Completed',arm,origin,len(rows),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('job',choices=['manifest','cache','fit'])
    parser.add_argument('arm',choices=ARMS,nargs='?')
    parser.add_argument('origin',nargs='?')
    args=parser.parse_args()
    if args.job=='manifest':
        manifest()
    elif args.job=='cache':
        cache(args.arm)
    else:
        run(args.arm,args.origin)
