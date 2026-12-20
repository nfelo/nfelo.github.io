"""Replay archived origins for newly verified historical intercontinental games."""
import sys
import tempfile
import json
from pathlib import Path
from league_comparison import (ROOT, np, update, duckdb, Counter, day_number, systems,
                               perturb, probabilities, verified_phase, DRIFT)


WINDOWS={
  "1998": {
    "origin": "1998-02-04",
    "check": [
      "c8023959229d7d2d867e2390a2d17064",
      "a240d2c722c93d975fee0432d6055a4e",
      "a376f8b1dc568a013fe1e70b89a5c66c"
    ],
    "ids": [
      "adbf18d4bd4caddced1681aa5aec3289",
      "aef0e1274a5b1ad3212551f05e4604c9",
      "6a069fb0d8f4f94b4618e2b9b6d66888",
      "63b2fe6fe729e7f1e3070943e55f16b8"
    ]
  },
  "2000": {
    "origin": "2000-01-05",
    "check": [
      "a8287d9aa46d101a3d2392561c066d8c",
      "ee5cca072e82aa1278fdc4710d221ffd",
      "19080873d8855b00a134fce4c4bec0c0"
    ],
    "ids": [
      "88c5b103bd6f46af1c242001805b8974",
      "f7d8c1c8d38944245b0dff9796dbcb07",
      "889579524553fbe6f7cd2e373e16d68f",
      "5d97686123107a33a6f76e5ca4354002",
      "d38034f5d957694f0f4e5cc7ac1fdea4",
      "a330f7757a281ae0c8986732c120680a",
      "a71cbe39fa6a85145120e159051176a1",
      "ab4f385cf103ab0895140db38d4bbc2c"
    ]
  },
  "2001": {
    "origin": "2001-02-20",
    "check": [
      "2c5c680f3abb412c3e0512ece4e94cdf",
      "f6118dc7933a2dd8dcfecf47e0e3c3e5",
      "30d68e7e39c8d13bd2eb335dc4911a53"
    ],
    "ids": [
      "22aaa657aeb2a15f491a3fb4d4218d14",
      "ca7d865b2abaa426807db3bd0d328673"
    ]
  },
  "2004": {
    "origin": "2004-02-03",
    "check": [
      "05ec7e6d699b3dceb2f52c75c164a668",
      "3ede49eeb4d4b9097375de4261b29af8",
      "53400289b5cb52353fd883388ac51045"
    ],
    "ids": [
      "0eab77d2cc144068bd5125930d4d5ff9"
    ]
  },
  "2005": {
    "origin": "2005-02-15",
    "check": [
      "6207f4059f5eb75ec8337435e5be9182",
      "9c409c751b4956593a473bc78511abc9",
      "1da2600936020cee1f6b3e87c16b7711"
    ],
    "ids": [
      "75517e85f14ea2f2406716600e02ea47"
    ]
  },
  "2006": {
    "origin": "2006-01-24",
    "check": [
      "5962f67f633882e305b990f242f8abf5",
      "a765abf9134138ad7ac19d64a7f9710b",
      "060a11cf910b9340e09a11f9211e82ea"
    ],
    "ids": [
      "21bd5dc8f48e4b4aaafdca5859e3a79f"
    ]
  },
  "2013": {
    "origin": "2013-01-23",
    "check": [
      "5a92e32537e9849a47f5964ca10e5828",
      "081ca6a43e58d9dabf0e818fba5f72ba",
      "5807d53fd702d4795ec19267973f2f8e"
    ],
    "ids": [
      "e9f0d1ad77851311574ca79c6053f42d"
    ]
  },
  "2016": {
    "origin": "2016-02-04",
    "check": [
      "eaa50081a39d28af8062db206c0286fc",
      "3b4d6314aa7b62597bb940ab81e3ddc3",
      "30ebc0e404d205fc57798043ed2025e6"
    ],
    "ids": [
      "35f2ec951443740b8a565a00bc34d8e4"
    ]
  }
}


def fixtures(db, origin, clubs):
    spec=WINDOWS[origin[:4]]
    with duckdb.connect(str(db), read_only=True) as conn:
        rows = conn.execute("""
            SELECT m.match_id,m.day::VARCHAR,m.kind,m.competition,h.code,a.code,
                   h.strength_region,a.strength_region,m.signed_home_advantage,
                   m.rating_outcome,m.status,m.result_basis
            FROM cup_matches_for_rating m JOIN clubs_for_rating h ON h.club=m.home
            JOIN clubs_for_rating a ON a.club=m.away
            WHERE m.match_id IN (SELECT unnest(?::VARCHAR[])) AND m.day>=?::DATE ORDER BY m.day,m.match_id
        """, [spec['ids']+spec['check'],origin]).fetchall()
    ids = {c[1]: i for i,c in enumerate(clubs)}
    keep = []
    skipped = Counter()
    for mid, day, kind, event, h, a, rh, ra, adv, y, status, basis in rows:
        # The return match was hosted by Pumas UNAM, who played the first leg.
        if (mid,day,h,a)==('35f2ec951443740b8a565a00bc34d8e4','2016-05-25','c9f3f54174479','cff830e52be91'):
            h='v10n_0a342fb1281ddb6f7e959b02'
        print('CHECK',json.dumps([mid,day,h,a,status,basis,h in ids,a in ids]))
        if h not in ids or a not in ids:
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
    with duckdb.connect(str(NEW),read_only=True) as db:
        for record in db.execute("""SELECT f.match_id,f.day::varchar,h.code,a.code,f.home_goals,f.away_goals,
              f.leg,f.aggregate_before_home,f.aggregate_after_home,f.status,f.competition,f.source_ref,f.rating_outcome
          FROM cup_matches_for_rating s JOIN cup_matches_for_rating f
            ON ((s.away=f.home AND (s.home=f.away OR (s.match_id='35f2ec951443740b8a565a00bc34d8e4' AND f.away=(SELECT club FROM clubs WHERE code='v10n_0a342fb1281ddb6f7e959b02')))) OR s.match_id=f.match_id) AND f.day BETWEEN s.day-30 AND s.day
          JOIN clubs h ON h.club=f.home JOIN clubs a ON a.club=f.away
          WHERE s.match_id IN (SELECT unnest(?::VARCHAR[])) ORDER BY f.day""",[WINDOWS[origin[:4]]['ids']]).fetchall():
            print('PAIR',json.dumps(record))
    cache('expanded')
    arrays, _, clubs, _ = design('expanded', origin)
    if arrays['node_day'].max() >= day_number(origin):
        raise ValueError('Future match in training prefix')
    fixture, omitted = fixtures(NEW, origin, clubs)
    membership = systems(NEW, clubs, origin)
    mu,var,values = predict(arrays,membership,fixture)
    mid,days,kinds,events,h,a,_,_,_,out = fixture
    for i,(l,r) in enumerate(zip(h,a)):
        row=dict(origin=origin,day=str(days[i]),match_id=str(mid[i]),home=clubs[l][1],away=clubs[r][1],
                 mean=float(mu[i]),variance=float(var[i]),competition=str(events[i]),
                 advantage=int(fixture[8][i]),home_region=str(fixture[6][i]),away_region=str(fixture[7][i]))
        print('PRED',json.dumps(row,separators=(',',':')))


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as work:
        run(WINDOWS[sys.argv[1]]['origin'],Path(work))
