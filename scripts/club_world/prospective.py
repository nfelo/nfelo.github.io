"""Append pre-match forecasts. Results are derived separately and never used for selection."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
from urllib.request import urlopen
import numpy as np
from region_fit import change, probabilities
from world_model import observed, verified_phase

ROOT = Path(__file__).resolve().parent
LOCK = 'prospective-forecasts.json'
RESULTS = 'prospective-results.json'
LABELS = ('home','draw','away')
GROUPS = (
    ('Champions League', 'UEFA Champions League', 'Champions League Qualification', 'UEFA Champions League Qualifying'),
    ('Europa League', 'UEFA Europa League', 'Europa League Qualification', 'UEFA Europa League Qualifying'),
    ('Conference League', 'UEFA Conference League', 'Conference League Qualification', 'UEFA Conference League Qualifying'),
    ('CAF Champions League', 'CAF Champions League Qualification'),
    ('CAF Confederation Cup', 'CAF Confed Cup'),
    ('Copa Libertadores', 'CONMEBOL Libertadores'),
    ('Copa Sudamericana', 'CONMEBOL Sudamericana', 'Copa Sudamericana Qualification'),
    ('Recopa Sudamericana', 'CONMEBOL Recopa'),
    ('AFC Champions League Elite', 'AFC Champions League', 'AFC Champions League Elite Qualification'),
    ('AFC Champions League Two', 'AFC Champions League Two Qualifying'),
    ('CONCACAF Champions Cup', 'Concacaf Champions Cup'),
    ('Concacaf Central American Cup', 'CONCACAF Central American Cup'),
    ('AFC Challenge League',), ('OFC Champions League',), ('FIFA Club World Cup',),
    ('FIFA Intercontinental Cup',), ('CAF Super Cup',), ('UEFA Super Cup',),
    ('Leagues Cup',), ('Campeones Cup',), ('Caribbean Club Championship',))
ALIASES = {s:g[0] for g in GROUPS for s in g}


def read(p):
    return json.loads(p.read_text(encoding='utf-8'))


def snapshot(raw, day):
    from lxml import html
    doc = html.fromstring(raw.decode('utf-8'))
    if doc.xpath('normalize-space(//h1[1])') != day:
        raise ValueError('ClubElo table has a different date')
    teams = {}
    for row in doc.xpath('//table[@class="ast"]/tr'):
        href = row.xpath('./td[1]/a/@href')
        value = row.xpath('normalize-space(./td[@class="r"][1])')
        if len(href)!=2 or not value.isnumeric() or not row.xpath('./td[1]/a/span[@class="Ast"]'):
            continue
        slug = href[1].strip('/')
        if slug in teams:
            raise ValueError('Ambiguous ClubElo identity')
        teams[slug] = int(value)
    if not teams:
        raise ValueError('No ratings on dated page')
    return teams, hashlib.sha256(raw).hexdigest()


def key(day, h, a):
    return day, *sorted((h,a))


def archive(paths):
    rows = {}
    for path in paths:
        if path and path.is_file():
            for r in read(path)['fixtures']:
                k = key(r['date'], r['home'], r['away'])
                if r['date']<=max(r['cutoff'],r['recorded_utc'][:10]) or (k in rows and r!=rows[k]):
                    raise ValueError('Conflicting or late forecast')
                rows[k] = r
    return rows


def capture(site, state, clubs, offsets, cov, rows, raw, now):
    today = now.date().isoformat()
    links = read(ROOT/'clubelo-links.json')
    if len(set(links.values())) != len(links):
        raise ValueError('Duplicate ClubElo mapping')
    table, digest = snapshot(raw,state.through)
    fixtures = []
    folder = site/'data/fixtures'
    for m in read(folder/'index.json')['months']:
        for r in read(folder/m['file'])['fixtures']:
            name = r['competition']['name']
            if name not in ALIASES or r['date']<=max(today,state.through):
                continue
            h,a = (r[s].get('club') for s in ('home','away'))
            if h in clubs and a in clubs and clubs[h]['country']!=clubs[a]['country']:
                fixtures.append((r,h,a))
    counts = Counter(key(r['date'],h,a) for r,h,a in fixtures)
    held = []
    for r,h,a in fixtures:
        k = key(r['date'],h,a)
        if k in rows:
            continue
        fc = r.get('forecast')
        host = r.get('host_country') or r['competition'].get('host_country')
        reason = None
        if counts[k]!=1:
            reason = 'ambiguous pair'
        elif not fc or fc['frozen_after']!=state.through or (r.get('neutral') is None and not host):
            reason = 'missing forecast or venue'
        elif any(links.get(i) not in table for i in (h,a)):
            reason = 'no verified ClubElo pair'
        if reason:
            held.append(dict(date=k[0],home=h,away=a,competition=r['competition']['name'],reason=reason))
            continue
        adv = (80*(int(clubs[h]['country']==host)-int(clubs[a]['country']==host)) if host else
               0 if r['neutral'] or r['competition'].get('kind')=='global' else 80)
        regions = [clubs[i]['strength_region'] for i in (h,a)]
        mean, var = state.contrast([h],[a],[k[0]],[adv])
        dm,dv = change([regions[0]],[regions[1]],offsets,cov)
        nf = [fc['probabilities'][x] for x in LABELS]
        if not np.allclose(nf,probabilities(mean+dm,var+dv)[0],rtol=0,atol=1.e-10):
            raise ValueError('The fixture differs from its stored forecast')
        slugs = [links[i] for i in (h,a)]
        ratings = [table[s] for s in slugs]
        diff = ratings[0]-ratings[1]+adv
        ce = probabilities(np.array([diff]),var+dv)[0].tolist()
        rows[k] = dict(date=k[0],home=h,away=a,names=[clubs[i]['name'] for i in (h,a)],
                       regions=regions,competition=r['competition']['name'],fixture=r['id'],
                       recorded_utc=now.isoformat(timespec='seconds'),cutoff=state.through,
                       source='https://clubelo.com/'+state.through,source_sha256=digest,slugs=slugs,
                       ratings=ratings,advantage=adv,variance=float((var+dv)[0]),
                       nfelo_mean=float((mean+dm)[0]),nfelo=nf,clubelo_signal=ce)
    return held


def score(rows, observations):
    results = defaultdict(list)
    for r in observations:
        results[key(r['day'],r['home'],r['away'])].append(r)
    scored = []
    unresolved = []
    for k,item in sorted(rows.items()):
        if not results[k]:
            continue
        r = results[k][0]
        if (len(results[k])!=1 or not verified_phase(r) or
            (r['home'],r['away'],r['advantage'])!=(item['home'],item['away'],item['advantage']) or
            ALIASES.get(r['competition'])!=ALIASES[item['competition']] or r['outcome'] not in (0,1,2)):
            unresolved.append(list(k))
            continue
        y = int(r['outcome'])
        data = dict(match=r['match_id'],fixture=item['fixture'],date=item['date'],outcome=LABELS[y],
                    group='cross-region' if len(set(item['regions']))>1 else item['regions'][0])
        for method in ('nfelo','clubelo_signal'):
            p = item[method]
            data[method] = dict(log_loss=-math.log(p[y]),brier=sum((v-(j==y))**2 for j,v in enumerate(p)))
        scored.append(data)
    aggregate = {}
    for group in ['all',*sorted({r['group'] for r in scored})]:
        eligible = [r for r in scored if group=='all' or r['group']==group]
        agg = dict(n=len(eligible))
        if eligible:
            for method in ('nfelo','clubelo_signal'):
                agg[method] = {n:sum(r[method][n] for r in eligible)/len(eligible) for n in ('log_loss','brier')}
        aggregate[group] = agg
    return dict(locked=len(rows),scores=aggregate,fixtures=scored,unresolved=unresolved)


def publish(site, previous, state, clubs, offsets, cov, db, *, raw=None):
    from presentation import write
    rows = archive([ROOT/'prospective-seed.json',*[p/LOCK for p in previous if p]])
    held = []
    status = 'checked'
    try:
        if raw is None:
            # Ask for the same completed date as the NFElo fit. A current-day URL
            # sometimes redirects to an undated homepage, which must be rejected.
            with urlopen('https://clubelo.com/'+state.through,timeout=12) as response:
                raw = response.read(4000000)
        candidate = rows.copy()
        held = capture(site,state,clubs,offsets,cov,candidate,raw,datetime.now(timezone.utc))
        rows = candidate
    except Exception as exc:
        # Optional upstream data must never stop the site update or erase a prior forecast.
        status = 'skipped '+type(exc).__name__
        print('Prospective comparison:',status,flush=True)
    after = (date.fromisoformat(min(rows)[0])-timedelta(days=1)).isoformat() if rows else None
    results = score(rows,observed(db,after) if after else [])
    write(site/'world'/LOCK,dict(order=LABELS,fixtures=[rows[k] for k in sorted(rows)]))
    write(site/'world'/RESULTS,dict(results,collection=status,held=held))
