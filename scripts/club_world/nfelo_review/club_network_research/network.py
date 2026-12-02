"""Research-only full-precision club/country/continent outcome model.

No production imports or writes. Predictions are frozen for an entire date.
The diagonal is used solely as a CG preconditioner, never as a covariance model.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date
import hashlib
import io
import json
import math
from pathlib import Path
import time
import zipfile

import duckdb
import numpy as np
from scipy.sparse import csr_matrix, diags
from scipy.sparse.linalg import LinearOperator, cg

FIELDS = 'match_id day season home away home_goals away_goals competition competition_key kind home_tier away_tier neutral cross_border status leg tie_key round_name source source_ref aggregate_before_home aggregate_after_home'.split()
BOUNDARY = {'continental', 'intercontinental', 'global', 'super_cup'}
FOREIGN = {'england', 'argentina', 'brazil', 'spain', 'italy', 'germany', 'netherlands', 'saudi-arabia', 'egypt'}
FAMILY = 'categorical-full-covariance-v1'


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def outcome_likelihood(difference, draw_peak=.285):
    """Return W/D/L probabilities, log-probability derivatives, and Fisher info.

    Differentiate clipping, probability floors and normalization as well, so
    the conditional expected score remains zero even at extreme differences.
    """
    exponent = max(-12., min(12., -float(difference) / 400.))
    odds = 10. ** exponent
    p = 1. / (1. + odds)
    away = odds / (1. + odds)
    alpha = 2. * draw_peak
    if not 0. < alpha < 1.:
        raise ValueError('draw_peak must lie strictly between 0 and .5')
    beta = math.log(10.) / 400. if abs(difference) < 4800. else 0.
    raw = (p * (1.-alpha+alpha*p), 2.*alpha*p*away, away*(1.-alpha+alpha*away))
    scores = (beta*away*(1.-alpha+2.*alpha*p)/(1.-alpha+alpha*p),
              beta*(away-p), -beta*p*(1.-alpha+2.*alpha*away)/(1.-alpha+alpha*away))
    clipped = tuple(max(1e-12, q) for q in raw)
    deriv = tuple(q*g if q > 1e-12 else 0. for q,g in zip(raw, scores))
    total = sum(clipped)
    centering = sum(deriv) / total
    probs = tuple(q/total for q in clipped)
    gradients = tuple(d/q-centering for q,d in zip(clipped, deriv))
    information = sum(q*g*g for q,g in zip(probs, gradients))
    return probs, gradients, information


class GaussianNetwork:
    def __init__(self, prior_sd, half_life):
        if half_life <= 0 or np.any(np.asarray(prior_sd) <= 0):
            raise ValueError('positive half-life and prior scales required')
        self.prior = 1. / np.asarray(prior_sd, dtype=float)**2
        self.J = diags(self.prior, format='csr')
        self.mean = np.zeros(len(self.prior))
        self.half_life = float(half_life)
        self.day = None
        self.numerics = dict(solves=0, iterations=0, max_relative_residual=0.)

    def advance(self, day):
        if self.day is not None:
            if day < self.day:
                raise ValueError('cannot move information backwards in time')
            decay = .5 ** ((day-self.day) / self.half_life)
            self.J.data *= decay
            self.J.setdiag(self.J.diagonal() + (1.-decay)*self.prior)
        self.day = day

    def solve(self, vector):
        norm = float(np.linalg.norm(vector))
        if not norm:
            return np.zeros_like(vector)
        rhs = vector / norm
        diagonal = self.J.diagonal()
        preconditioner = LinearOperator(self.J.shape, matvec=lambda x: x/diagonal)
        iterations = 0
        def count(_):
            nonlocal iterations
            iterations += 1
        solution, info = cg(self.J, rhs, M=preconditioner, rtol=1e-10,
                            atol=0., maxiter=1000, callback=count)
        residual = float(np.linalg.norm(self.J @ solution-rhs))
        if info != 0 or not np.isfinite(residual) or residual > 2e-8:
            raise ArithmeticError(f'full-precision solve failed: info={info}, residual={residual}')
        self.numerics['solves'] += 1
        self.numerics['iterations'] += iterations
        self.numerics['max_relative_residual'] = max(self.numerics['max_relative_residual'], residual)
        return solution * norm

    def update(self, observations):
        rows, cols, values, curvatures, gradients = [], [], [], [], []
        for row, (indices, signs, curvature, gradient) in enumerate(observations):
            if curvature < 0 or not math.isfinite(curvature+gradient):
                raise ValueError('invalid likelihood contribution')
            rows.extend([row]*len(indices)); cols.extend(indices); values.extend(signs)
            curvatures.append(curvature); gradients.append(gradient)
        if not observations:
            return
        X = csr_matrix((values, (rows, cols)), shape=(len(observations), len(self.mean)))
        self.J = (self.J + X.T @ diags(curvatures) @ X).tocsr()
        self.mean += self.solve(np.asarray(X.T @ np.asarray(gradients)))

    def variance(self, indices):
        x = np.zeros_like(self.mean)
        np.add.at(x, indices, 1.)
        value = float(x @ self.solve(x))
        if value < -1e-8:
            raise ArithmeticError('negative marginal variance')
        return max(0., value)


def period(year):
    return ('pre1950' if year < 1950 else '1950_1979' if year < 1980 else
            '1980_1999' if year < 2000 else '2000_2017' if year < 2018 else
            '2018_2022' if year < 2023 else '2023_2026')


class Replay:
    def __init__(self, clubs, config, half_life, input_hash, peaks=False):
        self.clubs = [dict(zip(('club','code','name','country','continent'), r)) for r in clubs]
        n = len(clubs)
        if [r[0] for r in clubs] != list(range(n)):
            raise ValueError('club IDs must be dense, ordered and zero-based')
        self.config = config
        self.countries = sorted({r[3] for r in clubs})
        self.continents = sorted({r[4] for r in clubs})
        ci = {v:n+i for i,v in enumerate(self.countries)}
        fi = {v:n+len(ci)+i for i,v in enumerate(self.continents)}
        self.cidx = np.array([ci[r[3]] for r in clubs])
        self.fidx = np.array([fi[r[4]] for r in clubs])
        mapping = {r[3]:r[4] for r in clubs}
        if any(mapping[r[3]] != r[4] for r in clubs):
            raise ValueError('country spans more than one continent')
        self.country_fidx = np.array([fi[mapping[c]] for c in self.countries])
        self.net = GaussianNetwork([config['club_prior_sd']]*n +
            [config['country_prior_sd']]*len(ci) + [config['confederation_prior_sd']]*len(fi), half_life)
        self.initialised = np.zeros(n, dtype=bool)
        self.played = np.zeros(n, dtype=np.int64)
        self.last_day = np.zeros(n, dtype=np.int64)
        self.last_tier = np.ones(n, dtype=np.int64)
        self.track_peaks = peaks
        self.peaks = {'published':{}, 'fixed_origin':{}}
        self.metrics = {}
        self.yearly = {}
        self.processed = 0
        self.last_date = None
        self.input_hash = input_hash
        identity = [FAMILY, clubs, config, half_life, peaks, input_hash, sha(__file__)]
        self.signature = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()

    def totals(self):
        n = len(self.clubs)
        return self.config['base_rating'] + self.net.mean[:n] + self.net.mean[self.cidx] + self.net.mean[self.fidx]

    def anchor(self):
        n = len(self.clubs)
        return float(np.max(self.net.mean[n:n+len(self.countries)] + self.net.mean[self.country_fidx]))

    def features(self, home, away):
        indices, signs = [home, away], [1., -1.]
        for a in (self.cidx, self.fidx):
            if a[home] != a[away]:
                indices.extend((int(a[home]), int(a[away]))); signs.extend((1., -1.))
        return indices, signs

    def snapshot(self, year):
        n = len(self.clubs)
        self.yearly[str(year)] = {c:dict(country=float(self.net.mean[n+i]),
            continent=float(self.net.mean[self.country_fidx[i]]),
            combined=float(self.net.mean[n+i]+self.net.mean[self.country_fidx[i]]))
            for i,c in enumerate(self.countries)}

    def record(self, r, probs, outcome, p):
        home, away = int(r[3]), int(r[4])
        groups = [('all', 1)]
        hc, ac = self.clubs[home], self.clubs[away]
        if r[13] and r[9] in BOUNDARY and hc['country'] != ac['country']:
            groups.append(('international', 1))
            for club, side in ((hc,1),(ac,-1)):
                if club['country'] in FOREIGN:
                    groups.append((club['country']+'_foreign', side))
            if hc['continent'] != ac['continent']:
                groups.append(('interconfederation', 1))
                groups.extend(((hc['continent']+'_global',1),(ac['continent']+'_global',-1)))
        loss = -math.log(probs[outcome])
        brier = sum((q-float(i == outcome))**2 for i,q in enumerate(probs))
        score = (1., .5, 0.)[outcome]
        predicted = probs[0]+.5*probs[1]
        groups_for_period = self.metrics.setdefault(p, {})
        for name, side in groups:
            acc = groups_for_period.setdefault(name, [0.]*6)
            pred, actual = (predicted,score) if side == 1 else (1.-predicted,1.-score)
            for i,v in enumerate((1.,loss,brier,pred,actual,(pred-actual)**2)):
                acc[i] += v

    def process_day(self, rows):
        day = date.fromisoformat(str(rows[0][1])).toordinal()
        year = date.fromordinal(day).year
        if self.last_date and self.last_date.year != year:
            self.snapshot(self.last_date.year)
        self.net.advance(day)
        tiers = defaultdict(lambda: [set(), set()])
        touched = defaultdict(int)
        for r in rows:
            if str(r[1]) != str(rows[0][1]):
                raise ValueError('mixed dates in batch')
            for club, tier in ((int(r[3]),r[10]), (int(r[4]),r[11])):
                tiers[club][0 if r[9] == 'league' else 1].add(max(1,int(tier)))
                touched[club] += 1
        for club, (league, other) in tiers.items():
            candidates = league or other
            if len(league) > 1 or (not self.initialised[club] and len(candidates) != 1):
                raise ValueError(f'ambiguous entry/league tier: {club}, {rows[0][1]}')
            if not self.initialised[club]:
                self.net.mean[club] = -(next(iter(candidates))-1)*self.config['tier_gap']
                self.initialised[club] = True
            if league or len(candidates) == 1:
                self.last_tier[club] = next(iter(candidates))
        totals = self.totals()
        observations = []
        p = period(year)
        for r in rows:
            home, away = int(r[3]), int(r[4])
            advantage = 0. if r[12] or r[9] == 'global' else self.config[
                'home_advantage_cross_border' if r[13] else 'home_advantage_domestic']
            probs, gradients, curvature = outcome_likelihood(totals[home]-totals[away]+advantage, self.config['draw_peak'])
            outcome = 0 if r[5] > r[6] else 2 if r[5] < r[6] else 1
            self.record(r, probs, outcome, p)
            indices, signs = self.features(home, away)
            weight = self.config['competition_weights'].get(r[9],1.)
            observations.append((indices, signs, weight*curvature, weight*gradients[outcome]))
        self.net.update(observations)
        for club, count in touched.items():
            self.played[club] += count
            self.last_day[club] = day
        if self.track_peaks:
            self.update_peaks(touched, day)
        self.processed += len(rows)
        self.last_date = date.fromordinal(day)

    def update_peaks(self, touched, day):
        totals, anchor = self.totals(), self.anchor()
        for club in sorted(touched):
            if self.played[club] < 50:
                continue
            values = {'published':float(totals[club]-anchor), 'fixed_origin':float(totals[club])}
            eligible = [mode for mode,value in values.items()
                        if value > self.peaks[mode].get(str(club),{}).get('rating',-math.inf)]
            if not eligible:
                continue
            se = math.sqrt(self.net.variance([club, self.cidx[club], self.fidx[club]]))
            if se > 145.:
                continue
            for mode in eligible:
                self.peaks[mode][str(club)] = dict(self.clubs[club], rating=values[mode],
                    date=date.fromordinal(day).isoformat(), se=se, matches=int(self.played[club]))

    def save(self, path):
        path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
        meta = dict(signature=self.signature, input_hash=self.input_hash, family=FAMILY,
            metrics=self.metrics, peaks=self.peaks, yearly=self.yearly, processed=self.processed,
            last_date=self.last_date.isoformat() if self.last_date else None,
            day=self.net.day, numerics=self.net.numerics)
        buffer = io.BytesIO()
        np.savez_compressed(buffer, mean=self.net.mean, data=self.net.J.data,
            indices=self.net.J.indices, indptr=self.net.J.indptr, initialised=self.initialised,
            played=self.played, last_day=self.last_day, last_tier=self.last_tier)
        temp = path.with_suffix(path.suffix+'.tmp')
        with zipfile.ZipFile(temp, 'w') as z:
            z.writestr('metadata.json', json.dumps(meta, sort_keys=True))
            z.writestr('arrays.npz', buffer.getvalue())
        temp.replace(path)

    def restore(self, path):
        with zipfile.ZipFile(path) as z:
            meta = json.loads(z.read('metadata.json'))
            if meta['signature'] != self.signature:
                raise ValueError('checkpoint input/config/model signature mismatch')
            with np.load(io.BytesIO(z.read('arrays.npz')), allow_pickle=False) as a:
                self.net.mean = a['mean'].copy()
                self.net.J = csr_matrix((a['data'],a['indices'],a['indptr']), shape=self.net.J.shape)
                for key in ('initialised','played','last_day','last_tier'):
                    setattr(self,key,a[key].copy())
        for key in ('metrics','peaks','yearly','processed'):
            setattr(self,key,meta[key])
        self.last_date = date.fromisoformat(meta['last_date']) if meta['last_date'] else None
        self.net.day = meta['day']; self.net.numerics = meta['numerics']

    def result(self):
        if self.last_date:
            self.snapshot(self.last_date.year)
        metrics = {p:{g:dict(matches=int(a[0]),log_loss=a[1]/a[0],brier=a[2]/a[0],
                    predicted_score=a[3]/a[0],actual_score=a[4]/a[0],overprediction=(a[3]-a[4])/a[0])
                    for g,a in groups.items()} for p,groups in self.metrics.items()}
        totals, anchor = self.totals(), self.anchor()
        latest = int(max(self.last_day, default=0))
        current = sorted((dict(c, rating=float(totals[i]-anchor), raw_rating=float(totals[i]))
                          for i,c in enumerate(self.clubs) if self.initialised[i] and self.last_day[i] >= latest-550),
                         key=lambda r:(-r['rating'],r['code']))
        for rank,row in enumerate(current,1): row['rank'] = rank
        return dict(family=FAMILY,half_life=self.net.half_life,input_sha256=self.input_hash,
            source_sha256=sha(__file__),signature=self.signature,matches=self.processed,
            last_date=self.last_date.isoformat() if self.last_date else None,periods=metrics,
            current=current,historical_peaks={m:sorted(v.values(),key=lambda r:(-r['rating'],r['code'])) for m,v in self.peaks.items()},
            peaks_evaluated=self.track_peaks,yearly_shared_components=self.yearly,numerics=self.net.numerics)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input',type=Path,required=True)
    ap.add_argument('--config',type=Path,default=Path(__file__).parent/'base/club_model.json')
    ap.add_argument('--half-life',type=float,required=True)
    ap.add_argument('--through',default='2017-12-31')
    ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--checkpoint',type=Path,required=True)
    ap.add_argument('--resume',action='store_true')
    ap.add_argument('--peaks',action='store_true')
    args = ap.parse_args()
    through = date.fromisoformat(args.through)
    config = json.loads(args.config.read_text())
    start = time.monotonic()
    c = duckdb.connect(str(args.input),read_only=True); c.execute('SET threads=2')
    clubs = c.execute('SELECT club,code,name,country,continent FROM clubs ORDER BY club').fetchall()
    model = Replay(clubs,config,args.half_life,sha(args.input),args.peaks)
    if args.resume:
        model.restore(args.checkpoint)
    conditions, params = ['day <= ?'], [through]
    if model.last_date:
        conditions.append('day > ?'); params.append(model.last_date)
    cursor = c.execute('SELECT '+','.join(FIELDS)+' FROM matches WHERE '+' AND '.join(conditions)+' ORDER BY day,match_id',params)
    rows, current_day = [], None
    last_saved = model.processed
    def flush():
        nonlocal last_saved
        model.process_day(rows)
        if model.processed-last_saved >= 50000:
            model.save(args.checkpoint)
            last_saved = model.processed
            print(json.dumps(dict(processed=model.processed,day=str(model.last_date),seconds=round(time.monotonic()-start,1))),flush=True)
    while batch := cursor.fetchmany(50000):
        for row in batch:
            if current_day is not None and row[1] != current_day:
                flush(); rows = []
            rows.append(row); current_day = row[1]
    if rows: flush()
    model.save(args.checkpoint)
    result = model.result(); result['seconds'] = time.monotonic()-start
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(dict(complete=True,matches=model.processed,periods=result['periods'],seconds=result['seconds'])),flush=True)


if __name__ == '__main__':
    main()
