"""Season-start forecasts for the European association calibration check."""
import sys
import tempfile
import json
from pathlib import Path
from league_comparison import (ROOT, np, update, duckdb, Counter, day_number, systems,
                               perturb, probabilities, verified_phase, DRIFT)


def fixtures(db, origin, clubs):
    end = str(int(origin[:4])+1)+'-07-01'
    with duckdb.connect(str(db), read_only=True) as conn:
        rows = conn.execute("""
            SELECT m.match_id,m.day::VARCHAR,m.kind,m.competition,h.code,a.code,
                   h.strength_region,a.strength_region,m.signed_home_advantage,
                   m.rating_outcome,m.status,m.result_basis
            FROM cup_matches_for_rating m JOIN clubs_for_rating h ON h.club=m.home
            JOIN clubs_for_rating a ON a.club=m.away
            WHERE m.kind='continental' AND h.strength_region='Europe'
              AND a.strength_region='Europe' AND m.day>=?::DATE AND m.day<?::DATE ORDER BY m.day,m.match_id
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


def predict(arrays, system, fixture):
    league = False
    adjustment = (0.,0.)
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
        means = x[:m.n-1]
        club_strength = np.r_[0.,means][last]
        return mu, part.sum(axis=0)/DRAWS + other, club_strength
    finally:
        factor.close()


def run(origin, work):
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
    mu,var,values = predict(arrays,membership,fixture)
    mid,days,kinds,events,h,a,_,_,_,out = fixture
    with duckdb.connect(str(NEW), read_only=True) as db:
        active = {r[0] for r in db.execute("""
            WITH recent AS (SELECT home,away FROM cup_matches_for_rating
                WHERE day<?::DATE AND day>=?::DATE-365)
            SELECT code FROM clubs JOIN (SELECT home AS club FROM recent UNION SELECT away FROM recent)
            USING(club)""",[origin,origin]).fetchall()}
    eng = [k for k in np.argsort(-values) if membership[k]=='england' and clubs[k][1] in active]
    england = {j:i+1 for i,j in enumerate(eng)}
    print('META',json.dumps([origin,len(mid),omitted,info['upstream']]))
    for i,(l,r) in enumerate(zip(h,a)):
        if membership[l]==membership[r]:
            continue
        row=[origin,str(days[i]),str(mid[i]),str(membership[l]),str(membership[r]),
             float(mu[i]),float(var[i]),int(out[i]),england.get(l,england.get(r,0)),str(events[i])]
        print('PRED',json.dumps(row,separators=(',',':')))


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as work:
        run(sys.argv[1]+'-09-01',Path(work))
