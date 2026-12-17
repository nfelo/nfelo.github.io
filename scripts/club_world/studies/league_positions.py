"""Compare current means and historical scores with dates and reference clubs fixed."""
import csv
from collections import defaultdict
import json
from pathlib import Path
import tempfile
from league_comparison import ROOT, systems, update, np, duckdb
from region_fit import INDEX, estimate
from world_model import day_number, next_day, roster


def table(path):
    with path.open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def interpolated(model, state, indices, days):
    # Interpolate just the local club term. Evaluate the shared process at
    # the actual benchmark date even when the club did not play that day.
    ids = np.asarray(indices)
    days = np.asarray(days)
    minimum = int(model.days.min())
    width = int(model.days.max())-minimum+1
    keys = model.clubs.astype(np.int64)*width+model.days-minimum
    left = np.searchsorted(keys, ids*width+days-minimum, side='right')-1
    end = np.r_[np.flatnonzero(np.diff(model.clubs)), model.n-1]
    if np.any(left<0) or not np.array_equal(model.clubs[left],ids):
        raise ValueError('Benchmark predates a club')
    right = np.minimum(left+1, end[ids])
    f = np.where(left==right,0.,(days-model.days[left])/np.maximum(1,model.days[right]-model.days[left]))
    local = np.r_[0.,state[:model.n-1]]
    value = local[left]+f*(local[right]-local[left])
    grid, = model.grids
    return value+grid.basis(ids,days)@state[model.n-1:]


def review(folder):
    update.paths(folder)
    update.compiled(folder)
    from ledger import NEW
    from ledger_sync import build
    from regional_revision import RatingModel
    from regional_multilevel import mean_fit
    from replay import cache, design
    root = ROOT.parents[1]
    world = root/'public/clubs/world'
    info = build(root/'club-state', NEW)
    origin = next_day(info['through'])
    cache('expanded')
    arrays, _, clubs, _ = design('expanded', origin)
    group = systems(NEW, clubs, origin)
    ids = {c[1]: i for i,c in enumerate(clubs)}
    country = roster(NEW)
    day = day_number(info['through'])
    model = RatingModel(arrays, {'association':np.unique(group, return_inverse=True)[1]}, day)
    x, _, factor = mean_fit(model, np.zeros(model.dimension), lambda *_:None)
    factor.close()
    del factor
    rows = table(world/'current-rankings.csv')
    idx = np.array([ids[r['code']] for r in rows])
    off = estimate(json.loads((world/'calibration-history.json').read_text()), origin)[0]
    value = interpolated(model, x, idx, np.full(len(idx), day))
    value += [off[INDEX[r['strength_region']]] for r in rows]
    order = np.lexsort((np.array([r['code'] for r in rows]), -value))
    ratings = value + 2000. - value[order[:10]].mean()
    ranks = np.argsort(order)+1
    current = {}
    for co in ('England','Brazil','Argentina','Japan','Egypt','Spain','Germany','Italy','France'):
        ii = [i for i,r in enumerate(rows) if r['country_name']==co]
        if ii:
            current[co] = dict(best=[min(ii)+1,int(ranks[ii].min())],
                               top20=[sum(i<20 for i in ii),int((ranks[ii]<=20).sum())])
    selected = [{'club':r['name'],'rank':[i+1, int(ranks[i])],
                 'points':[float(r['rating']),round(float(ratings[i]),2)]}
                for i,r in enumerate(rows) if i<20 or ranks[i]<=20 or
                r['name'] in ('Boca Juniors','River Plate','Palmeiras','Flamengo','Al Ahly','Ajax','Kawasaki Frontale')]
    names = defaultdict(set)
    for i,c in enumerate(clubs):
        names[c[2]+' ('+country[c[1]]['country_name']+')'].add(i)
    peak = table(world/'historical-peaks.csv')
    ids_list, dates, keep = [], [], []
    for r in peak:
        refs = r['benchmark_clubs'].split(' | ')
        if len(refs)!=10 or any(len(names[k])!=1 for k in refs) or r['club_id'] not in ids:
            continue
        ids_list.extend([ids[r['club_id']], *[next(iter(names[k])) for k in refs]])
        dates.extend([day_number(r['peak_date'])]*11)
        keep.append(r)
    means = interpolated(model, x, ids_list, dates).reshape(-1,11)
    revised = 2000.+means[:,0]-means[:,1:].mean(axis=1)
    prior = np.array([float(r['peak_rating']) for r in keep])
    examples = [{'club':r['club'], 'day':r['peak_date'],
                 'points':[round(float(prior[i]),2),round(float(revised[i]),2)]}
                for i,r in enumerate(keep) if int(r['rank'])<=10 or r['club'] in
                ('Ferro Carril Oeste','Rosario Central','Boca Juniors','River Plate','Palmeiras','Flamengo',
                 'Al Ahly','Ajax','Kawasaki Frontale','Brighton & Hove Albion','Arsenal FC')]
    return dict(through=info['through'], current_clubs=len(idx), systems=current, tracked=selected,
                fixed_peak_date=dict(matched=len(keep),unmatched=len(peak)-len(keep),examples=examples,
                                     absolute_change_p50_p95_max=np.quantile(abs(revised-prior),[.5,.95,1.]).tolist()))


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as work:
        result = review(Path(work))
        print('RANKCHECK',json.dumps(result,ensure_ascii=False,allow_nan=False))
