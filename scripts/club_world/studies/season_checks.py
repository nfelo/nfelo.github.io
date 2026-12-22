"""Frozen promotion, form and regional forecast comparisons. No production writes."""
import argparse
from collections import Counter, defaultdict
import gc
import json
from pathlib import Path

from league_comparison import (ROOT, DRIFT, day_number, duckdb, np, probabilities,
                               systems, update, verified_phase)
from compare_offsets import design, estimate, original, REGIONS

YEARS = range(2021, 2027)
LEAGUES = {'england', 'france', 'germany', 'italy', 'spain'}
CUPS = {'FIFA Club World Cup', 'FIFA Intercontinental Cup'}


def posterior(through, folder, draws):
    """Keep contemporaneous joint club samples. Nothing after through enters this fit."""
    from compute import SEED, fitted, noise, save, inputs
    folder.mkdir(exist_ok=True)
    path = folder/'joint.npz'
    if path.is_file():
        with np.load(path) as cache:
            if str(cache['signature']) != inputs(through)[-1]:
                raise ValueError('Input or solver changed. Use a new directory.')
            if len(cache['draws']) >= draws:
                return {k: cache[k][:draws] if k == 'draws' else cache[k] for k in cache.files}
    _, clubs, stamp, m, x, fisher, solver = fitted(through, folder)
    try:
        ends = np.r_[np.flatnonzero(np.diff(m.clubs)), m.n - 1]
        if m.days.max() > day_number(through) or len(ends) != len(clubs):
            raise ValueError('Invalid training prefix')
        strength = np.r_[0., x][ends]
        # Last observed state at least 90 days before each club's last game.
        key = m.clubs.astype(np.int64)*100000 + m.days
        prev = np.maximum(np.r_[0, ends[:-1]+1], np.searchsorted(key, key[ends]-90, side='right')-1)
        gap = m.days[ends]-m.days[prev]
        change = np.where((gap>=90) & (gap<=180), strength-np.r_[0., x][prev], 0.)
        sample = []
        for j in range(draws):
            rng = np.random.default_rng(np.random.SeedSequence([SEED,j]))
            dev, _, _ = solver.solve(noise(m, fisher, rng), tol=7e-8)
            sample.append(np.r_[0., dev][ends])
        result = dict(signature=stamp, code=np.array([r[1] for r in clubs]), day=m.days[ends],
                      mu=strength, momentum=change, draws=np.array(sample))
        save(path, **result)
        return result
    finally:
        solver.close()


def window(year, winter):
    if winter:
        return f'{year-1}-12-31',f'{year}-01-01',f'{year}-05-31',year-1
    return f'{year}-08-01',f'{year}-08-02',f'{year}-12-20',year


def matches(db, year, state, excluded, winter):
    through,first,last,prior_year = window(year,winter)
    if state['day'].max() > day_number(through):
        raise ValueError('Future information in predictor')
    codes = state['code']
    ids = {c:i for i,c in enumerate(codes)}
    with duckdb.connect(str(db), read_only=True) as con:
        country = dict(con.sql('SELECT code,country FROM clubs_for_rating').fetchall())
        prior = dict(con.execute("""
            WITH league AS (SELECT * FROM cup_matches_for_rating WHERE kind='league'
                AND day BETWEEN ?::DATE AND ?::DATE),
            appearances AS (SELECT home AS club, home_tier AS tier FROM league
                UNION ALL SELECT away,away_tier FROM league)
            SELECT code,min(tier) FROM appearances JOIN clubs_for_rating USING(club)
            GROUP BY code HAVING count(tier)>=8 AND min(tier)=max(tier)
            """, [f'{prior_year}-01-01', f'{prior_year}-06-30']).fetchall())
        data = con.execute("""
            SELECT m.match_id,m.day::VARCHAR,m.kind,h.code,a.code,m.home_tier,m.away_tier,
                   m.signed_home_advantage,m.rating_outcome,m.status,m.result_basis
            FROM cup_matches_for_rating m JOIN clubs_for_rating h ON h.club=m.home
            JOIN clubs_for_rating a ON a.club=m.away
            WHERE m.kind IN ('league','domestic_cup') AND m.day BETWEEN ?::DATE AND ?::DATE
              AND m.home_tier IN (1,2) AND m.away_tier IN (1,2)
              AND h.strength_region='Europe' AND a.strength_region='Europe'
              AND ((m.kind='league' AND m.home_tier=m.away_tier)
                  OR (m.kind='domestic_cup' AND m.home_tier<>m.away_tier))
            ORDER BY m.day,m.match_id""", [first,last]).fetchall()
    teams = [(i,c,None,country[c]) for i,c in enumerate(codes)]
    system = systems(db, teams, first)
    kept = []
    for mid,date,kind,home,away,ht,at,adv,y,status,basis in data:
        if home not in ids or away not in ids:
            if country[home] in LEAGUES or country[away] in LEAGUES:
                excluded['absent_club'] += 1
            continue
        h,a = ids[home],ids[away]
        if system[h] not in LEAGUES or system[h]!=system[a]:
            continue
        if y is None or not verified_phase(dict(status=status,basis=basis)):
            excluded['unverified_phase'] += 1
            continue
        delta = 0
        if kind=='domestic_cup':
            label = 'cup_second'
            delta = ht-at
        else:
            label = 'league'
            if home in prior and away in prior:
                moves = (prior[home],prior[away])
                if ht==1 and sorted(moves)==[1,2]:
                    label,delta = 'promoted',moves[0]-moves[1]
                if ht==2 and sorted(moves)==[1,2]:
                    label,delta = 'relegated',moves[1]-moves[0]
        kept.append((mid,day_number(date),h,a,adv,y,system[h],label,delta))
    if not kept or len(set(r[0] for r in kept))!=len(kept):
        raise ValueError('Empty season or duplicate fixture')
    return tuple(np.asarray(c) for c in zip(*kept))


def score(output, name, groups, y, sign, base, alt):
    if not len(y):
        return
    target = np.eye(3)[y]
    n = len(y)
    def loss(p):
        if not (np.isfinite(p).all() and (p>0.).all() and np.allclose(p.sum(1),1.)):
            raise ValueError('Invalid probabilities')
        return np.c_[-np.log(p[np.arange(n),y]), ((p-target)**2).sum(1)]
    src, candidate = loss(base), loss(alt)
    diff = candidate-src
    keys, g = np.unique(groups,return_inverse=True)
    row = dict(matches=n,groups=len(keys),baseline=src.mean(0).tolist(),
               candidate=candidate.mean(0).tolist(),delta=diff.mean(0).tolist())
    if len(keys)>1:
        d = np.array([np.bincount(g.ravel(),weights=v) for v in (diff-diff.mean(0)).T])
        row['paired_se'] = (np.linalg.norm(d,axis=1)*np.sqrt(len(keys)/(len(keys)-1))/n).tolist()
    if np.all(sign!=0):
        row['observed'] = float((.5+sign*(1-y)/2).sum())
        for key,p in [('expected',base),('adjusted',alt)]:
            row[key] = float((.5+sign*(p[:,0]-p[:,2])/2).sum())
    output[name] = row


def predict(mu, var):
    p = probabilities(mu, var, 80)
    if not np.allclose(p, probabilities(-mu,var,80)[:,::-1], rtol=0., atol=2e-12):
        raise ValueError('Asymmetric forecasts')
    return p


def domestic(db, work, draws, winter):
    pools = defaultdict(list)
    excluded = Counter()
    for y in YEARS:
        cutoff = window(y,winter)[0]
        folder = work/(f'winter-{y}' if winter else str(y))
        fit = posterior(cutoff,folder,draws)
        _,day,h,a,adv,outcome,system,label,direction = matches(db,y,fit,excluded,winter)
        mu = fit['mu'][h]-fit['mu'][a]+adv
        var = np.mean((fit['draws'][:,h]-fit['draws'][:,a])**2,axis=0)
        var += DRIFT*(2*day-fit['day'][h]-fit['day'][a])
        base = predict(mu,var)
        active = np.minimum(fit['day'][h],fit['day'][a]) >= day_number(cutoff)-100
        trend = fit['momentum'][h]-fit['momentum'][a]
        for test,mask,sign,shift in [
                ('promoted',label=='promoted',direction,-25.*direction),
                ('relegated',label=='relegated',direction,25.*direction),
                ('relegated_lower',label=='relegated',direction,-25.*direction),
                ('cup_second',label=='cup_second',direction,-25.*direction),
                ('form',(label!='cup_second') & active,np.sign(trend),.5*trend),
                ('strong_form',(label!='cup_second') & active & (abs(trend)>=20),np.sign(trend),.5*trend)]:
            alt = predict(mu+shift,var)
            for suffix,subset in [('',mask),('_england',mask & (system=='england')),
                                  ('_other',mask & (system!='england'))]:
                if subset.any():
                    pools[test+suffix].append((np.full(subset.sum(),y),outcome[subset],sign[subset],
                                               base[subset],alt[subset]))
        gc.collect()
    result = {}
    for key, rows in pools.items():
        args = [np.concatenate(c) for c in zip(*rows)]
        score(result,key,*args)
        result[key]['seasons'] = [int(x[0][0]) for x in rows]
        annual = {}
        for row in rows:
            score(annual,int(row[0][0]),*row)
        result[key]['annual_deltas'] = [r['delta'] for r in annual.values()]
    return dict(excluded=dict(excluded),draws=draws,samples=result)


def regional(history):
    """Change the regional half-life, using only data known before each forecast origin."""
    pools = defaultdict(list)
    for origin in sorted({r['origin'] for r in history if r['origin']>='2014-01-01'}):
        test = [r for r in history if r['origin']==origin]
        if any(r['day']<origin for r in test):
            raise ValueError('Forecast after kick-off')
        A = design(test,REGIONS)
        means = np.array([r['mean'] for r in test])
        variances = np.array([r['variance'] for r in test])
        forecasts = []
        for off,cov,_ in [original(history,origin),estimate(history,origin,half_life=4.)]:
            forecasts.append(predict(means+A@off, variances+np.einsum('ij,jk,ik->i',A,cov,A)))
        for match,base,alt in zip(test,*forecasts):
            pair = (match['home_region'],match['away_region'])
            values = (match['edition'],match['outcome'],0,base,alt)
            pools['all'].append(values)
            if match['competition'] not in CUPS:
                continue
            pools['global'].append(values)
            for reg in ('South America','Asia','Africa'):
                if reg not in pair:
                    continue
                values = (match['edition'],match['outcome'],1 if pair[0]==reg else -1,base,alt)
                pools[reg].append(values)
                if match['day'][:4]!='2025':
                    pools[reg+'_outside_2025'].append(values)
                if reg=='South America' and 'Asia' in pair:
                    pools['South America v Asia'].append(values)
    result = {}
    for key,rows in pools.items():
        score(result,key,*(np.asarray(col) for col in zip(*rows)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path,help='Dedicated scratch directory for this input snapshot')
    parser.add_argument('--snapshot',type=Path,default=ROOT.parents[1],
                        help='Repository containing club-state and public/clubs/world')
    parser.add_argument('--draws',type=int,default=16,choices=(8,16,128))
    parser.add_argument('--winter',action='store_true',help='Use the second set of six windows')
    opt = parser.parse_args()
    work = opt.work.resolve()
    work.mkdir(parents=True,exist_ok=True)
    update.paths(work)
    from ledger import NEW
    from ledger_sync import build, verified_parts
    history = opt.snapshot/'public/clubs/world/calibration-history.json'
    bundle = opt.snapshot/'club-state'
    upstream = verified_parts(bundle)[1]
    result = dict(regional=regional(update.read(history)),history_sha256=update.sha(history))
    result['upstream'] = upstream
    manifest = work/'study-source.json'
    if not NEW.exists():
        build(bundle,NEW)
        manifest.write_text(json.dumps(dict(upstream=upstream,ledger=update.sha(NEW))))
    if not manifest.exists() or update.read(manifest)!=dict(upstream=upstream,ledger=update.sha(NEW)):
        raise ValueError('Use a dedicated work directory for each input snapshot')
    update.compiled(work)
    result['domestic'] = domestic(NEW,work,opt.draws,opt.winter)
    tag = 'winter' if opt.winter else 'autumn'
    (work/f'{tag}-{opt.draws}.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':
    main()
