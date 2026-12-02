"""Publish the selected model through the existing club site's normal entry points."""
import base64
import copy
import csv
import hashlib
import json
from pathlib import Path
import re
import shutil
import numpy as np
from region_fit import INDEX, REGIONS, change, probabilities, quadrature
from world_model import DRIFT, day_number

HERE=Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    text=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n'
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.is_file() or path.read_bytes()!=text.encode():
        tmp=path.with_name(path.name+'.part');tmp.write_text(text,encoding='utf-8');tmp.replace(path)


def matchup_packet(state, table, offsets, cov):
    # Store every participant in state order so float32 rows retain covariance across clubs.
    nodes,weights=quadrature()
    return dict(through=state.through,cut=state.cut,draw_count=len(state.draws),drift=DRIFT,
        keys=list(map(str,state.codes)),mu=(state.mean + np.asarray([offsets[INDEX[r['strength_region']]] for r in table])).tolist(),
        region=[INDEX[r['strength_region']] for r in table],last=state.last.tolist(),cov=cov.tolist(),nodes=nodes.tolist(),
        weights=weights.tolist(),draws=base64.b64encode(np.ascontiguousarray(state.draws.T,dtype='<f4').tobytes()).decode())


def fixture_forecasts(site, state, clubs, offsets, cov):
    root=site/'data/fixtures';index=read(root/'index.json')
    result={};partitions={}
    for month in index['months']:
        path=root/month['file']
        if path.parent!=root or not path.is_file():raise ValueError('Invalid fixture partition')
        partitions[path]=read(path)
    from december import reviewed_fixtures
    supplemental=reviewed_fixtures(partitions,root,state,clubs)
    for path,part in partitions.items():
        games=part['fixtures']; eligible=[]
        games.sort(key=lambda r:(r['date'],str(r['id'])))
        for r in games:
            h,a=r['home'].get('club'),r['away'].get('club')
            # Only completed days may enter a model. A fixture on the cutoff day has no safe forecast.
            if r['date']<=state.through or h not in state.ids or a not in state.ids or h==a:
                r['forecast']=None;continue
            countries=[clubs[k]['country'] for k in (h,a)]
            competition=r.get('competition') or {}
            host=r.get('host_country') or competition.get('host_country')
            if host:
                adv=80*(int(countries[0]==host)-int(countries[1]==host))
            elif r.get('neutral') or competition.get('kind')=='global':
                adv=0
            elif r.get('neutral') is None:
                r['forecast']=None;continue
            else:
                adv=45 if countries[0]==countries[1] else 80
            eligible.append((r,h,a,adv))
        if eligible:
            homes=[g[1] for g in eligible];aways=[g[2] for g in eligible]
            means,var=state.contrast(homes,aways,[g[0]['date'] for g in eligible],[g[3] for g in eligible])
            dm,dv=change([clubs[k]['strength_region'] for k in homes],[clubs[k]['strength_region'] for k in aways],offsets,cov)
            for (r,_,_,_),p in zip(eligible,probabilities(means+dm,var+dv)):
                r['forecast']=dict(frozen_after=state.through,method='Regional club model, joint regulation-time forecast',
                                   probabilities=dict(zip(('home','draw','away'),p.tolist())))
        for r in games:
            if r['id'] in result:raise ValueError('Duplicate upcoming fixture ID')
            result[r['id']]=r['forecast']
    index['months']=[dict(month=p.stem,file=p.name,count=len(v['fixtures']),first=v['fixtures'][0]['date'],last=v['fixtures'][-1]['date'])
                     for p,v in sorted(partitions.items()) if v['fixtures']]
    index.update(count=len(result),frozen_after=state.through)
    write(root/'index.json',index)
    return result,partitions,supplemental


def patch_js(path):
    source=path.read_text(encoding='utf-8')
    marker='/* NFElo regional club release */'
    if marker in source:return
    def once(old,new):
        nonlocal source
        if source.count(old)!=1:raise ValueError('Club application integration point changed: '+old[:60])
        source=source.replace(old,new)
    once('  function logistic10(difference)',marker+'\n'+(HERE/'forecast.js').read_text()+'\n  function logistic10(difference)')
    once('Number(meta.parameters[crossBorder ?', 'Number((meta.world_parameters || meta.parameters)[crossBorder ?')
    once('    const clubs = rankings.clubs;\n    const first =', '''    const posterior = decodeWorld(await getJSON("world-forecasts.json"));
    const clubs = rankings.clubs;
    const first =''')
    once('const probabilities = threeWay(difference, Number(meta.parameters.draw_peak));',
         'const probabilities = worldForecast(posterior,one.code,two.code,advantage,posterior.cut);')
    once('      const difference = Number(one.mean) - Number(two.mean) + advantage;\n', '')
    once('const club = payload.club;', 'const club = { ...payload.club, ...(clubMap.get(code) || {}) };')
    once('club.active ? `current rank no. ${club.rank}`', 'club.rank ? `current rank no. ${club.rank}`')
    once('Club, nation and confederation all matter.', 'How clubs are compared')
    once('  const rating = (value) => {', '  const rating = (value) => {\n    if (value == null) return "—";')
    once('  const number = (value, digits = 0) => {', '  const number = (value, digits = 0) => {\n    if (value == null) return "—";')
    once('>Nations</button>', '>Archived nation ratings</button>')
    once('<p class="eyebrow">Opening of each year</p><h2>Rating histories</h2>',
         '<p class="eyebrow">Archived estimates at the opening of each year</p><h2>Rating histories</h2>')
    once('How the hierarchy works →','How the ratings work →')
    old='Peaks are estimates after a match; match strength and upset probabilities use estimates before it. The rating reference and data coverage change over history, so this list does not establish the greatest team across eras.'
    once(old,'Peaks compare a club with the ten strongest active clubs linked to it by results in the previous two years. Domestic opponents can supply the international connection. Match records and annual rankings retain their archived estimates.')
    once('<div class="record-tabs" role="tablist"', '<p><a href="world/NFElo_Historical_Club_Peaks.html">Search every eligible historical peak →</a></p><div class="record-tabs" role="tablist"')
    once('peakRecordsHTML(records.peaks)', 'peakRecordsHTML(records.peaks.slice(0,250))')
    once('after ${number(row.matches_at_peak)} results',
         '${number(row.matches_at_peak)} results · ${number(row.international_matches_730d)} international in the preceding 730 days')
    once('<div><dt>Producing result</dt>', '<div><dt>International matches in the preceding 730 days</dt><dd>${number(row.international_matches_730d)}</dd></div><div><dt>Match on peak date</dt>')
    source=source.replace('aria-label="Post-match club peaks"','aria-label="Historical club peaks"').replace('Post-match peak','Historical peak').replace('Match that produced it','Match on peak date')
    once('async function methodologyPage(query = new URLSearchParams()) {','''async function methodologyPage(query = new URLSearchParams()) {
    if (bootstrap.meta.world_model && query.get("section") !== "archive") {
      setTitle("Club ratings methodology");
      content.innerHTML = (await getJSON("world-method.json")).html;
      return;
    }''')
    once('const items = faqItems();','const edits = '+json.dumps(read(HERE/'faq.json'),ensure_ascii=False)+';\n    const items = faqItems().map(([q,a]) => [q,edits[q] || a]);')
    once('the club, nation and confederation hierarchy','how club strengths and regions are estimated')
    once('<p class="eyebrow">Opening of each year</p><h2>Rating history</h2>',
         '<p class="eyebrow">Archived estimates at the opening of each year</p><h2>Rating history</h2>')
    once('<h2>Highest-rated matches</h2></div><a href="#/records">All records', '<h2>Highest-rated archived matches</h2></div><a href="#/records">All records')
    source=source.replace('Club, nation and confederation hierarchy','Club ratings model')
    path.write_text(source,encoding='utf-8')


def publish(site, world, state, clubs, history, offsets, cov, sync, db=None):
    # 'site' is an isolated generation built from the site's normal source export.
    data=site/'data'
    original=read(data/'clubs.json')['clubs'];by_code={r['code']:r for r in original}
    if db is not None:
        from world_model import database_rows
        missing=[str(k) for k in state.codes if by_code.get(k,{}).get('tier') is None]
        if missing:
            rows=database_rows(db,'''WITH sides AS (
                SELECT c.code,m.day,m.match_id,m.home_tier AS tier FROM clubs c JOIN matches m ON m.home=c.club
                WHERE c.code IN (SELECT unnest(?::VARCHAR[])) AND m.home_tier IS NOT NULL
                UNION ALL SELECT c.code,m.day,m.match_id,m.away_tier FROM clubs c JOIN matches m ON m.away=c.club
                WHERE c.code IN (SELECT unnest(?::VARCHAR[])) AND m.away_tier IS NOT NULL)
                SELECT code,arg_max(tier,struct_pack(d:=day,k:=match_id)) AS tier FROM sides GROUP BY code''',[missing,missing])
            for r in rows:clubs[r['code']]['tier']=r['tier']
    fit_matches=int(state.matches.sum()//2)
    obsolete={code for code,r in by_code.items() if r['name'].endswith(' (unresolved legacy identity)')}
    public=copy.copy(state)
    mask=np.array([k not in obsolete for k in state.codes])
    for k in ('mean','codes','teams','matches','first','last'):setattr(public,k,getattr(state,k)[mask])
    public.draws=state.draws[:,mask];public.ids={code:i for i,code in enumerate(public.codes)}
    state=public
    table=state.table(clubs,offsets,cov)
    ranked=sorted((r for r in table if r['rank']),key=lambda r:r['rank'])
    raw={r['code']:r for r in table}
    top=[]
    for r in ranked:
        o={**by_code.get(r['code'],{}),**r,'mean':r['rating'],'provisional':False}
        top.append(o)
    new_catalog=[]
    for code in sorted(set(by_code)|set(raw)):
        current=raw.get(code)
        if current:
            new_catalog.append({**by_code.get(code,{}),**current,'mean':current['rating'],'provisional':not bool(current['rank'])})
        else:
            new_catalog.append(dict(by_code[code],active=False,provisional=True,rank=None,mean=None,rating=None,se=None))
    packet=matchup_packet(state,table,offsets,cov)
    write(data/'world-forecasts.json',packet)
    forecast,parts,supplemental=fixture_forecasts(site,state,clubs,offsets,cov)
    for path,rows in parts.items():write(path,rows)
    def refresh(rows):
        for r in rows:r['forecast']=forecast.get(r['id'])
    bootstrap=read(data/'bootstrap.json')
    bootstrap['upcoming_fixtures']=sorted((r for part in parts.values() for r in part['fixtures']),key=lambda r:(r['date'],str(r['id'])))[:10]
    recent=read(data/'results/recent.json')
    available={}
    if db is not None:
        from world_model import database_rows
        ids=[r['id'] for r in recent['results']]
        available={r['match_id']:r['home'] in state.ids and r['away'] in state.ids for r in database_rows(db,
            '''SELECT m.match_id,h.code AS home,a.code AS away FROM matches m JOIN clubs h ON h.club=m.home
               JOIN clubs a ON a.club=m.away WHERE m.match_id IN (SELECT unnest(?::VARCHAR[]))''',[ids])}
        available={k:available.get(k,False) for k in ids}
    def update_results(rows):
        for r in rows:
            if r['id'] in available:r['rating_eligible']=available[r['id']]
    update_results(recent['results']);update_results(bootstrap.get('recent_results',[]));write(data/'results/recent.json',recent)
    write(data/'rankings.json',dict(active_days=550,clubs=top))
    write(data/'clubs.json',dict(clubs=new_catalog))
    catalog={r['code']:r for r in new_catalog}
    for path in (data/'club').glob('*.json'):
        detail=read(path);code=detail['club']['code']
        if code in catalog:detail['club'].update(catalog[code])
        fixtures=[r for r in detail.get('upcoming_fixtures',[]) if r['id'] in forecast]
        known={r['id'] for r in fixtures}
        fixtures.extend(r for r in supplemental if r['id'] not in known and code in (r['home']['club'],r['away']['club']))
        if fixtures or 'upcoming_fixtures' in detail:detail['upcoming_fixtures']=sorted(fixtures,key=lambda r:(r['date'],str(r['id'])))
        refresh(fixtures);update_results(detail.get('recent_results',[]));write(path,detail)
    # Reviewed additions can have their own codes. Provide reachable detail pages for these.
    for r in new_catalog:
        path=data/'club'/(r['code']+'.json')
        if not path.is_file():write(path,dict(club=r,annual=[],match_years=[],upcoming_fixtures=[],recent_results=[]))
    meta=read(data/'meta.json')
    meta.update(world_model='regional-clubs-1',model_version='Regional club ratings',results_through=state.through,
                active_days=550,active_clubs=len(ranked),rated_clubs=len(new_catalog),world_estimated_clubs=len(table),matches=sync['upstream_matches'],
                world_training_results=fit_matches,world_retained_matches=sync['matches'],fixtures=len(forecast))
    meta['world_parameters']=dict(home_advantage_domestic=45,home_advantage_cross_border=80,draw_peak=.285)
    bootstrap.update(meta=meta,top=top[:20]);write(data/'meta.json',meta);write(data/'bootstrap.json',bootstrap)
    definition=read(world/'peak-records.json');records=read(data/'records.json')
    records['peaks']=definition['peaks'];records['definitions']['peaks']=definition['rules'];write(data/'records.json',records)
    write(data/'world-method.json',dict(html=(HERE/'method.html').read_text().replace('@@DATE@@',state.through)))
    publication=read(data/'publication.json');publication['fixtures']=len(forecast);write(data/'publication.json',publication)
    dates=read(data/'indexes/dates.json')
    counts={}
    for part in parts.values():
        for r in part['fixtures']:counts[r['date']]=counts.get(r['date'],0)+1
    date_map={r['date']:r for r in dates['dates']}
    for day in set(date_map)|set(counts):
        date_map.setdefault(day,dict(date=day,results=0,unresolved=0))['fixtures']=counts.get(day,0)
    dates['dates']=[date_map[k] for k in sorted(date_map)];write(data/'indexes/dates.json',dates)
    if db is not None:
        from december import score
        write(world/'december-results.json',score(db))
    evidence=read(data/'records-evidence.json')
    evidence.update(source='Reviewed club match network and contemporary top-ten benchmark',model_sha256=read(world/'generation.json')['model'])
    write(data/'records-evidence.json',evidence)
    patch_js(site/'clubs.js')
    checksum=hashlib.sha256((site/'clubs.js').read_bytes()).hexdigest()[:12]
    page=site/'index.html';source=page.read_text()
    source=re.sub(r'clubs\.js\?v=[a-zA-Z0-9._-]+','clubs.js?v='+checksum,source)
    page.write_text(source)
    with (world/'current-rankings.csv').open('w',encoding='utf-8',newline='') as f:
        cols=['rank','name','country_name','strength_region','rating','se','matches','last','code']
        w=csv.DictWriter(f,cols,extrasaction='ignore',lineterminator='\n');w.writeheader();w.writerows(ranked)
    return dict(ranked_clubs=len(ranked),modeled_clubs=len(table),future_fixtures=len(forecast),
                forecast_fixtures=sum(v is not None for v in forecast.values()))
