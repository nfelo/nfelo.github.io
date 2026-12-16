"""Apply a dated club posterior to current rankings and future regulation forecasts."""
import json
import csv
import hashlib
from club_lineage import RESERVES
from pathlib import Path
import duckdb
import numpy as np
from region_fit import INDEX, REGIONS, change, estimate, probabilities

MIN_MATCHES = 50
ACTIVE_DAYS = 180
RECENT_DAYS = 365
MIN_RECENT = 10
ROOT = Path(__file__).resolve().parent
DRIFT = 60.0**2 / 365.0
EVENTS = ('FIFA Club World Cup', 'FIFA Intercontinental Cup', 'Intercontinental Cup',
          'Copa Libertadores', 'Copa Sudamericana','J.League Cup / Copa Sudamericana Championship',
          'Recopa Sudamericana','Copa Interamericana','FIFA Derby of the Americas',
          'FIFA Challenger Cup','FIFA Intercontinental Cup final','FIFA African-Asian-Pacific Cup')


def day_number(value):
    return int(np.datetime64(value, 'D').astype(int))


def next_day(value):
    return str(np.datetime64(value, 'D') + np.timedelta64(1, 'D'))


def database_rows(db, sql, params=()):
    with duckdb.connect(str(db), read_only=True) as conn:
        result = conn.execute(sql, params)
        keys = [col[0] for col in result.description]
        return [dict(zip(keys, row)) for row in result.fetchall()]


def roster(db):
    return {r['code']: r for r in database_rows(db,
        'SELECT code,name,country,country_name,country_code,continent,strength_region FROM clubs_for_rating')}


def activity(db, through):
    """Measure the same retained matchdays used for the current fit, at its own cutoff."""
    return {r['code']: r['n'] for r in database_rows(db, """
        WITH recent AS (SELECT day,home,away FROM cup_matches_for_rating
            WHERE day>CAST(? AS DATE)-?::INTEGER AND day<=CAST(? AS DATE) AND rating_outcome IS NOT NULL),
        sides AS (SELECT day,home AS club FROM recent UNION ALL SELECT day,away FROM recent)
        SELECT code,count(DISTINCT day) AS n FROM sides JOIN clubs USING(club) GROUP BY code
        """, [through, RECENT_DAYS, through])}


class Current:
    def __init__(self, path):
        with np.load(path, allow_pickle=False) as model:
            self.through = str(model['through'])
            self.teams = model['teams']
            self.mean = model['mean'].astype(float)
            self.draws = model['draws'].astype(float)
            self.first = model['first_day']; self.last = model['last_day']
            self.matches = model['matches']
        self.codes = self.teams[:, 0]
        self.ids = {code: idx for idx, code in enumerate(self.codes)}
        self.cut = day_number(self.through)
        if len(self.ids) != len(self.mean) or self.draws.shape != (128, len(self.mean)):
            raise ValueError('Malformed current club posterior')
        if self.last.max() > self.cut or not np.isfinite(self.draws).all():
            raise ValueError('Invalid posterior dates or draws')

    def contrast(self, homes, aways, dates, advantages):
        h = np.array([self.ids[code] for code in homes], int)
        a = np.array([self.ids[code] for code in aways], int)
        d = np.array([day_number(s) for s in dates])
        if np.any(d < self.cut) or np.any(h == a):
            raise ValueError('Match predates the fitted state or has identical participants')
        m = self.mean[h] - self.mean[a] + np.asarray(advantages)
        v = np.mean((self.draws[:, h] - self.draws[:, a])**2, axis=0)
        return m, v + DRIFT * (2*d - self.last[h] - self.last[a])

    def table(self, clubs, offsets, covariance, recent):
        r = np.array([INDEX[clubs[k]['strength_region']] for k in self.codes])
        active = self.last >= self.cut - ACTIVE_DAYS
        coverage = np.array([recent.get(k, 0) for k in self.codes])
        senior = np.array([k not in RESERVES for k in self.codes])
        eligible = np.flatnonzero(active & senior & (self.matches >= MIN_MATCHES) & (coverage >= MIN_RECENT))
        if not len(eligible):
            raise ValueError('No clubs meet the current ranking criteria')
        mu = self.mean + offsets[r]
        order = eligible[np.lexsort((self.codes[eligible], -mu[eligible]))]
        # Use the published top ten for both the level and its joint uncertainty.
        elite = order[:10]
        centered = 2000.0 + mu - mu[elite].mean()
        variance = np.mean((self.draws - self.draws[:, elite].mean(axis=1)[:, None])**2, axis=0)
        drift = DRIFT * (self.cut - self.last)
        variance += drift + drift[elite].sum()/len(elite)**2
        variance[elite] -= 2*drift[elite]/len(elite)
        design = np.eye(len(REGIONS))[r]
        design -= design[elite].mean(axis=0)
        variance += np.einsum('ij,jk,ik->i', design, covariance, design)
        rank = {int(i): n for n, i in enumerate(order, 1)}
        return [dict(clubs[k], rating=round(float(centered[i]), 4), se=round(float(np.sqrt(max(0, variance[i]))), 4),
                     rank=rank.get(i), active=bool(active[i]), matches=int(self.matches[i]),
                     recent_matchdays=int(coverage[i]), reserve=not bool(senior[i]),
                     first=str(np.datetime64(int(self.first[i]), 'D')), last=str(np.datetime64(int(self.last[i]), 'D')))
                for i, k in enumerate(self.codes)]


def observed(db, after='1997-12-31', *, cross_only=False):
    extra = ('AND h.strength_region<>a.strength_region AND m.competition IN (SELECT unnest(?))' if cross_only else '')
    return database_rows(db, f'''SELECT m.match_id,CAST(m.day AS VARCHAR) AS day,m.competition,
        h.code AS home,a.code AS away,h.strength_region AS home_region,a.strength_region AS away_region,
        m.signed_home_advantage AS advantage,m.rating_outcome AS outcome,m.status,m.result_basis AS basis
        FROM cup_matches_for_rating m JOIN clubs_for_rating h ON h.club=m.home
        JOIN clubs_for_rating a ON a.club=m.away WHERE m.day>? {extra} ORDER BY m.day,m.match_id''',
        [after, list(EVENTS)] if cross_only else [after])


def verified_phase(r):
    return not (r['status'] or '').upper().startswith(('E','P','AET')) or r['basis']=='reviewed_90_minutes'


def december_contrasts():
    """Use the verified November posterior for the announced neutral-site pairings.

    This is a training input only. The original public forecast files stay frozen.
    """
    path = ROOT / 'seed/state.npz'
    manifest = json.loads((path.parent / 'generation.json').read_text())
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest['files']['state.npz']:
        raise ValueError('November posterior checksum changed')
    frozen = Current(path)
    if frozen.through != '2026-11-30':
        raise ValueError('The December forecast origin changed')
    contrasts = {}
    with (ROOT / 'evidence/december-original.csv').open(newline='') as f:
        for row in csv.DictReader(f):
            day, a, b = row['day'], row['first_id'], row['second_id']
            if row['venue'] != 'neutral' or day <= frozen.through:
                raise ValueError('Review December fixture date and ground')
            m, v = frozen.contrast([a],[b],[day],[0])
            for home,away,sign in [(a,b,1),(b,a,-1)]:
                contrasts[day,home,away] = dict(mean=sign*float(m[0]),variance=float(v[0]),
                    origin=next_day(frozen.through),edition='FIFA Intercontinental Cup 2026')
    return contrasts


def refresh_history(db, immutable, previous, state):
    """Preserve frozen pair contrasts. Remap or remove a fixture only with evidence."""
    archive = {r['match_id']:r for r in previous}
    archive.update({r['match_id']:r for r in immutable})
    kept, held = [], []
    frozen = december_contrasts()
    for r in observed(db, cross_only=True):
        k = r['match_id']; old = archive.get(k)
        if not verified_phase(r):
            held.append([k, 'unverified regulation score']); continue
        announced = frozen.get((r['day'],r['home'],r['away']))
        if announced and not r['advantage'] and r['competition'].startswith('FIFA '):
            kept.append(dict(r, **announced))
        elif old and all(old[x] == r[x] for x in ('day','home','away','competition')):
            kept.append(dict(old, outcome=r['outcome'], home_region=r['home_region'], away_region=r['away_region'],
                             mean=old['mean'] + r['advantage'] - old['advantage'], advantage=r['advantage']))
        elif state is not None and r['day'] > state.through and r['home'] in state.ids and r['away'] in state.ids:
            m, v = state.contrast([r['home']], [r['away']], [r['day']], [r['advantage']])
            kept.append(dict(r, origin=next_day(state.through), edition=r['competition']+' '+r['day'][:4],
                             mean=float(m[0]), variance=float(v[0])))
        else:
            held.append([k, 'no matching pre-match state'])
    return kept, held


def adjusted(history, through, selected):
    if selected:
        return estimate(history, next_day(through))[:2]
    return np.zeros(len(REGIONS)), np.zeros((len(REGIONS), len(REGIONS)))


def frozen_score(db, path, history):
    state = Current(path); offsets, cov = adjusted(history, state.through, True)
    all_games = observed(db, state.through)
    games = [r for r in all_games if verified_phase(r) and r['home'] in state.ids and r['away'] in state.ids]
    home = [r['home_region'] for r in games]; away = [r['away_region'] for r in games]
    m,v = state.contrast([r['home'] for r in games],[r['away'] for r in games],[r['day'] for r in games],[r['advantage'] for r in games])
    adjust,var = change(home, away, offsets, cov)
    y = np.array([r['outcome'] for r in games], int)
    report = {}
    for name, p in [('independent', probabilities(m,v)), ('regional', probabilities(m+adjust, v+var))]:
        scores = np.c_[-np.log(p[np.arange(len(y)),y]),np.sum((p-np.eye(3)[y])**2,axis=1)]
        report[name] = {k:dict(games=int(mask.sum()),log_loss=float(scores[mask,0].mean()),
            brier=float(scores[mask,1].mean())) for k,mask in
            [('all',np.ones(len(y),bool)),('cross_confederation',np.array(home)!=np.array(away)),
             *[(r,(np.array(home)==r)|(np.array(away)==r)) for r in REGIONS]] if mask.any()}
    return dict(fit_through=state.through,latest=max(r['day'] for r in all_games),retained=len(all_games),
                scored=len(games),missing=len(all_games)-len(games),cross_confederation=int((np.array(home)!=np.array(away)).sum()),
                scores=report)
