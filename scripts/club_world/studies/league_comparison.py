"""Reproduce the paired, date-frozen comparison in LEAGUE-STUDY.md."""
import argparse
from collections import Counter
import gc
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import update
import duckdb
import numpy as np
from region_fit import estimate, change, probabilities
from world_model import day_number, verified_phase, DRIFT

ORIGINS = ('2000-01-05', '2005-12-11', '2009-12-09', '2012-12-06', '2015-12-10',
           '2019-12-11', '2022-02-03', '2024-09-22', '2025-06-14', '2026-08-26')


def systems(db, clubs, origin):
    # A cross-border league (e.g. Welsh clubs playing in England) gets one
    # dominant system. Only past domestic league appearances enter the vote.
    with duckdb.connect(str(db), read_only=True) as conn:
        rows = conn.execute("""
            WITH league AS (SELECT competition_key,home,away,day FROM cup_matches_for_rating
                WHERE kind='league' AND day < ?::DATE AND day >= ?::DATE - 1095),
            sides AS (SELECT competition_key,day,home AS club FROM league UNION ALL
                      SELECT competition_key,day,away FROM league),
            appearances AS (SELECT competition_key,day,code,country FROM sides JOIN clubs USING(club)),
            votes AS (SELECT competition_key,country,count(*) AS n FROM appearances GROUP BY ALL),
            winners AS (SELECT competition_key,country FROM votes
                        QUALIFY n * 2 > sum(n) OVER (PARTITION BY competition_key)),
            by_system AS (SELECT code,w.country,count(*) AS n,max(day) AS last_seen FROM appearances a
                          JOIN winners w USING(competition_key) GROUP BY code,w.country)
            SELECT * FROM by_system
            QUALIFY row_number() OVER (PARTITION BY code ORDER BY n DESC,last_seen DESC,country)=1
        """, [origin, origin]).fetchall()
    mapping = {code: name for code, name, *_ in rows}
    return np.array([mapping.get(c[1], c[3]) for c in clubs])


def fixtures(db, origin, clubs):
    end = str(np.datetime64(origin) + np.timedelta64(120, 'D'))
    with duckdb.connect(str(db), read_only=True) as conn:
        rows = conn.execute("""
            SELECT m.match_id,m.day::VARCHAR,m.kind,m.competition,h.code,a.code,
                   h.strength_region,a.strength_region,m.signed_home_advantage,
                   m.rating_outcome,m.status,m.result_basis
            FROM cup_matches_for_rating m JOIN clubs_for_rating h ON h.club=m.home
            JOIN clubs_for_rating a ON a.club=m.away
            WHERE m.day>=?::DATE AND m.day<?::DATE ORDER BY m.day,m.match_id
        """, [origin, end]).fetchall()
    ids = {c[1]: i for i,c in enumerate(clubs)}
    keep = []
    skipped = Counter()
    for mid, day, kind, event, h, a, rh, ra, adv, y, status, basis in rows:
        if y is None or not verified_phase(dict(status=status, basis=basis)):
            skipped['unverified_phase'] += 1
        elif h not in ids or a not in ids:
            skipped['absent_club'] += 1
        else:
            keep.append((mid,day,kind,event,ids[h],ids[a],rh,ra,adv,y))
    if not keep or len({r[0] for r in keep}) != len(keep):
        raise ValueError('No fixtures, or duplicate keys')
    return tuple(np.asarray(c) for c in zip(*keep)), dict(skipped)


def perturb(model, fisher, rng):
    """Sample a right side with covariance equal to the full fitted precision."""
    from regional_revision import PARAMETERS, STEP
    b = model.X.T @ (np.sqrt(fisher)*rng.standard_normal(len(fisher)))
    d = np.sqrt(model.a['time_precision'])*rng.standard_normal(model.n-1)
    b[:model.n-1] += d-np.r_[d[1:], 0.]
    b += model.entry.T @ (np.sqrt(2.)/250.*rng.standard_normal(model.entry.shape[0]))
    start = model.n-1
    for g in model.grids:
        sd, half = PARAMETERS['association']
        rho = 2.**(-STEP/half)
        links = np.ones(g.n, dtype=bool)
        links[g.offset+g.first] = False
        z = rng.standard_normal(g.n)
        z[~links] /= sd
        z[links] /= sd*np.sqrt(1.-rho*rho)
        part = b[start:start+g.n]
        part += z
        part[:-1] -= rho*np.where(links[1:], z[1:], 0.)
        start += g.n
    assert start == model.dimension
    return b


def predict(arrays, system, fixture, adjustment, league):
    from regional_revision import RatingModel
    from regional_multilevel import mean_fit
    from compute import SEED, DRAWS
    _,dates,_,_,home,away,_,_,adv,_ = fixture
    days = dates.astype('datetime64[D]').astype(np.int32)
    groups = {'association': np.unique(system, return_inverse=True)[1]} if league else {}
    m = RatingModel(arrays, groups, int(days.max()))
    last = np.r_[np.flatnonzero(np.diff(m.clubs)), m.n-1]
    h, a = last[home], last[away]
    contrast = m.contrasts(h, a, days)
    mu_reg, var_reg = adjustment
    x, _, factor = mean_fit(m, np.zeros(m.dimension), lambda *_:None)
    try:
        fisher = m.likelihood(x)[2]
        mu = contrast@x + adv + mu_reg
        part = np.zeros((2, len(days)))
        for j in range(DRAWS):
            rng = np.random.default_rng(np.random.SeedSequence([SEED,j]))
            draw, _, _ = factor.solve(perturb(m, fisher, rng), tol=7.e-8)
            part[j//(DRAWS//2)] += (contrast@draw)**2
            if (j+1) % 32 == 0:
                print('Joint draws', league, j+1, flush=True)
        other = DRIFT*(2*days - m.days[h] - m.days[a]) + var_reg
        prob = probabilities(mu, part.sum(axis=0)/DRAWS + other)
        rev = probabilities(-mu, part.sum(axis=0)/DRAWS + other)
        if not (np.allclose(prob, rev[:,::-1], atol=1e-11, rtol=0.) and
                np.allclose(prob.sum(axis=1),1.) and (prob>0).all()):
            raise ValueError('Invalid or asymmetric predictions')
        return [prob, *[probabilities(mu, half*2/DRAWS + other) for half in part]]
    finally:
        factor.close()


def summaries(fixture, systems, arms):
    mid, dates, kind, event, h, a, rh, ra, _, y = fixture
    international = np.isin(kind, ['continental', 'global', 'intercontinental'])
    different = systems[h] != systems[a]
    continental = international & (rh == ra)
    cross = international & (rh != ra)
    masks = dict(all=np.ones(len(y), bool), domestic=~international,
                 continental=continental, other_system=continental & different,
                 cross_region=cross, global_cup=cross & np.isin(kind, ['global', 'intercontinental']),
                 cwc_2025=cross & (kind=='global') & (dates>='2025-01-01') & (dates<'2026-01-01'))
    for region in ('Europe','Africa','Asia','South America','North America','Oceania'):
        masks[region] = continental & different & (rh == region)
    masks['England'] = continental & different & ((systems[h]=='england') | (systems[a]=='england'))
    masks['Brazil'] = continental & different & ((systems[h]=='brazil') | (systems[a]=='brazil'))
    masks['CONMEBOL_world'] = cross & ((rh=='South America') | (ra=='South America'))
    scores = np.stack([np.column_stack((-np.log(p[np.arange(len(y)), y]),
                      np.sum((p - np.eye(3)[y])**2, axis=1))) for arm in arms for p in arm], axis=1)
    if not np.isfinite(scores).all():
        raise ValueError('Nonfinite predictive scores')
    output = {}
    for key, mask in masks.items():
        if not mask.any():
            continue
        sums = scores[mask].sum(axis=0).reshape(2, 3, 2)
        row = dict(n=int(mask.sum()), sums=sums[:,0].tolist(),
                   half_delta=(sums[1,1:]-sums[0,1:]).tolist())
        if key in ('England','Brazil','CONMEBOL_world'):
            first = (rh=='South America') if key=='CONMEBOL_world' else systems[h]==key.lower()
            def oriented(z):
                return float(np.where(first,z,1.-z)[mask].sum())
            row.update(points=[oriented(1.-y*.5)] +
                       [oriented(p[:,0]+.5*p[:,1]) for p, *_ in arms])
        output[key] = row
    return output


def run(origin, dest, work):
    update.paths(work)
    update.compiled(work)
    from ledger import NEW
    from ledger_sync import build
    from replay import cache, design
    info = build(ROOT.parents[1]/'club-state', NEW)
    cache('expanded')
    arrays, _, clubs, _ = design('expanded', origin)
    if arrays['node_day'].max() >= day_number(origin):
        raise ValueError('Future match in training prefix')
    fixture, omitted = fixtures(NEW, origin, clubs)
    membership = systems(NEW, clubs, origin)
    history = json.loads((ROOT/'evidence/calibration-history.json').read_text())
    reg, cov, n = estimate(history, origin)
    adjustment = change(fixture[6], fixture[7], reg, cov)
    print('Prefix', origin, len(arrays['home']), len(clubs), len(fixture[0]), omitted, flush=True)
    # Exercise report grouping on a uniform forecast before the expensive fits.
    dummy = np.full((len(fixture[0]), 3), 1./3.)
    summaries(fixture, membership, [[dummy]*3]*2)
    arms = []
    for league in (False, True):
        arms.append(predict(arrays, membership, fixture, adjustment, league))
        gc.collect()
    result = dict(origin=origin, through=str(fixture[1][-1]), training=len(arrays['home']),
                  clubs=len(clubs), systems=len(set(membership)), prior_regional_matches=n,
                  upstream=info['upstream'], omitted=omitted, scores=summaries(fixture, membership, arms))
    dest.write_text(json.dumps(result, indent=2, allow_nan=False, sort_keys=True)+'\n')
    print('WINDOW', json.dumps(result, allow_nan=False, separators=(',',':')), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('origin', choices=ORIGINS)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        run(args.origin, args.output, Path(folder))
