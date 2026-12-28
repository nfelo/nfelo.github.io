"""One common league correction, shared uncertainty and dated forecast evidence."""
import bisect
import copy
from collections import defaultdict
from datetime import date
import gzip
import json
import hashlib
from pathlib import Path
import numpy as np
from region_fit import INDEX, change
from world_model import Current, adjusted, database_rows, next_day, verified_phase
from league_calibration import Calibration
from studies.league_comparison import systems

BASIS = Path(__file__).with_name('league-basis.json.gz')
STAMP = '886b38eca818ec4142157a1d80bc7b3cfe97d2afa86c90a12a8dd1512091f023'
FEED = 'league-forecasts.json'


def read_basis():
    data = BASIS.read_bytes()
    if hashlib.sha256(data).hexdigest() != STAMP:
        raise ValueError('League calibration basis changed')
    return json.loads(gzip.decompress(data))


def memberships(db, clubs, origin):
    teams = [(i, k, row['name'], row['country']) for i,(k,row) in enumerate(clubs.items())]
    return dict(zip(clubs, map(str, systems(db, teams, origin))))


def evolve(basis, added, until):
    adj = Calibration.load(basis['state'])
    if until < adj.day:
        raise ValueError('Cut-off precedes the league checkpoint')
    dates = {until}
    buckets = defaultdict(list)
    for r in basis['rows'] + added:
        if r['day'] >= until:
            continue
        if not (adj.day <= r['day'] and r['origin'] <= r['day']):
            raise ValueError('Incorrect league evidence date')
        if r['origin'] > adj.day:
            dates.add(r['origin'])
        d = date.fromisoformat(r['day'])
        close = date(d.year + int(d.month == 12), 1 + d.month % 12, 1).isoformat()
        dates.add(min(close, until))
        buckets[r['day']].append(r)
    cuts = sorted(dates)
    batches = defaultdict(list)
    for day in sorted(buckets):
        end = cuts[bisect.bisect_right(cuts, day)]
        batches[end].extend(buckets[day])
    for end in cuts:
        adj.assimilate(batches[end], end)
    adj.validate()
    return adj


def update_evidence(db, through, clubs, candidates, basis):
    """Reuse previously frozen contrasts, then look only at genuine earlier raw fits."""
    # The source refresh can finish a late fixture on the last feed date.
    # Start immediately after the final match in the frozen calibration sample.
    last_observation = max((r['day'] for r in basis['rows']),default=basis['through'])
    saved, shots = {}, {}
    for folder, gen in candidates:
        if gen['through'] > through:
            continue
        if (folder/FEED).is_file():
            packet = json.loads((folder/FEED).read_bytes())
            if packet['through'] != gen['through']:
                raise ValueError('League and club archives have different cutoffs')
            if packet['basis'] != STAMP:
                raise ValueError('Another league calibration version was supplied')
            for obs in packet['rows']:
                old = saved.get(obs['match_id'])
                freeze = ('day','home','away','advantage','competition','origin','mean','variance','hl','al')
                if old and any(obs[k] != old[k] for k in freeze):
                    raise ValueError('Two different forecasts share a match ID')
                saved[obs['match_id']] = obs
        if gen['through'] < through:
            shots[gen['through']] = folder
    if through < basis['through']:
        raise ValueError('League basis would include results after publication date')
    games = database_rows(db, """
      WITH upcoming AS (
        SELECT *, count(*) over (partition by day,least(home,away),greatest(home,away)) AS copies
        FROM cup_matches_for_rating WHERE day > ?::DATE AND day <= ?::DATE
      )
      SELECT m.match_id,m.day::varchar AS day,m.competition,h.code AS home,a.code AS away,
             m.rating_outcome AS outcome,m.status,m.result_basis AS basis,
             m.signed_home_advantage AS advantage,m.copies
      FROM upcoming m JOIN clubs_for_rating h ON h.club=m.home
                      JOIN clubs_for_rating a ON a.club=m.away
      WHERE m.kind in ('global','continental','intercontinental')
         OR (m.kind='super_cup' and m.competition in
             ('UEFA Super Cup','CAF Super Cup','CONMEBOL Recopa','Recopa Sudamericana','Campeones Cup'))
      ORDER BY m.day,m.match_id""",[last_observation,through])
    rows, held, used = [], [], {}
    for g in games:
        h,a,k = g['home'],g['away'],g['match_id']
        if (g['copies'] != 1 or not verified_phase(g) or g['outcome'] not in (0,1,2)
            or (g['status'] != 'F' and g['basis'] != 'reviewed_90_minutes') or g['advantage'] is None):
            held.append([k,'ambiguous or unverified regulation score'])
            continue
        if k in saved:
            r = saved[k]
            if any(r[x] != g[x] for x in ('home','away','day','advantage','competition')):
                held.append([k,'fixture identity or venue changed'])
                continue
            rows.append(dict(r, y=g['outcome']))
            continue
        cut = max((x for x in shots if x < g['day']), default=None)
        if cut is None:
            held.append([k,'no earlier club fit'])
            continue
        if cut not in used:
            folder = shots[cut]
            base = Current(folder/'state.npz')
            if base.through != cut:
                raise ValueError('Club snapshot date mismatch')
            history = json.loads((folder/'calibration-history.json').read_bytes())
            used[cut] = base, memberships(db, clubs, next_day(cut)), adjusted(history,cut,True)
        base,system,(reg,cov) = used[cut]
        if system[h] == system[a]:
            continue
        if h not in base.ids or a not in base.ids:
            held.append([k,'club not in earlier fit'])
            continue
        m,v = base.contrast([h],[a],[g['day']],[g['advantage']])
        dm,dv = change([clubs[h]['strength_region']],[clubs[a]['strength_region']],reg,cov)
        rows.append(dict(match_id=k,origin=next_day(cut),day=g['day'],home=h,away=a,competition=g['competition'],
                         advantage=g['advantage'],hl=system[h],al=system[a],mean=float(m[0]+dm[0]),
                         variance=float(v[0]+dv[0]),y=g['outcome']))
    if len({x['match_id'] for x in rows}) != len(rows):
        raise ValueError('Repeated league forecast')
    return dict(basis=STAMP,through=through,rows=rows,held=held)


def attach(base, system, adj):
    """Append a covariance factor in the same units as the existing joint draws."""
    if next_day(base.through) != adj.day:
        raise ValueError('League and club cut-off dates differ')
    adj.add(system[k] for k in base.codes)
    idx = np.array([adj.index[system[k]] for k in base.codes])
    out = copy.copy(base)
    out.mean = base.mean + adj.mean[idx]
    factor = np.linalg.cholesky(adj.cov).T if adj.scale else np.zeros_like(adj.cov)
    out.draws = np.vstack([base.draws / np.sqrt(len(base.draws)), factor[:,idx]])
    out.draws *= np.sqrt(len(out.draws))
    out.league = (base, system, adj)
    return out


def apply(world, db, state, clubs, candidates):
    from presentation import write
    basis = read_basis()
    packet = update_evidence(db, state.through, clubs, candidates, basis)
    write(world/FEED,packet)
    manifest = world/'generation.json'
    if manifest.exists():
        from ledger_sync import write_json
        gen = json.loads(manifest.read_bytes())
        gen['league_feed_sha256'] = hashlib.sha256((world/FEED).read_bytes()).hexdigest()
        write_json(manifest,gen)
    origin = next_day(state.through)
    adj = evolve(basis,packet['rows'],origin)
    system = memberships(db,clubs,origin)
    corrected = attach(state,system,adj)
    write(world/'league-calibration.json',dict(through=state.through,prior=basis['earlier']+len(basis['rows']),
           new_results=len(packet['rows']),held=len(packet['held']),scale=adj.scale,half_life_years=adj.half,
           shifts={name:float(adj.mean[j]) for j,name in enumerate(adj.names)}))
    return corrected


def browser_inputs(state, table, cov):
    """Compress the same distribution for the existing match calculator."""
    regions = [INDEX[r['strength_region']] for r in table]
    if not hasattr(state,'league'):
        return state.draws,regions,cov
    base,system,adj = state.league
    groups = {}
    reg = []
    for k,j in zip(state.codes,regions):
        reg.append(groups.setdefault((j,adj.index[system[k]]),len(groups)))
    r,l = np.array(list(groups)).T
    joint = cov[np.ix_(r,r)] + adj.cov[np.ix_(l,l)]
    return base.draws[:,[base.ids[k] for k in state.codes]],reg,joint


def prior_shift(world,db,clubs,cutoff):
    """The year-on-year comparison also stops strictly at its own cut-off."""
    packet = json.loads((world/FEED).read_bytes())
    if packet['basis'] != STAMP:
        raise ValueError('Unknown league basis')
    origin = next_day(cutoff)
    adj = evolve(read_basis(),packet['rows'],origin)
    system = memberships(db,clubs,origin)
    return {k:float(adj.mean[adj.index[v]]) if v in adj.index else 0. for k,v in system.items()}
