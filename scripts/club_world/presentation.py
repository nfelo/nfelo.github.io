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
from club_lineage import MERGED, MODERN, BR_ALIASES, BR_STATE, BR_TIERS
from world_model import DRIFT, day_number, activity, ACTIVE_DAYS, RECENT_DAYS, MIN_RECENT, MIN_MATCHES
from profile_data import publish_club_profiles, publish_reviewed_histories
from history_revisions import (publish_history_revisions, reconcile_recent_results, resolve_fixture_clubs,
                               remove_archived_duplicates, update_fixture_counts)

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
    resolve_fixture_clubs(partitions, clubs, HERE/'overlay')
    reviewed_fixtures(partitions,root,state,clubs)
    removed=remove_archived_duplicates(partitions)
    update_fixture_counts(site/'data',partitions,removed)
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
    return result,partitions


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
    once('async function clubPage(code) {', 'async function clubPage(code) {\n    code = bootstrap.meta.club_redirects?.[code] || code;')
    once('const club = payload.club;', 'const club = { ...payload.club, ...(clubMap.get(code) || {}) };')
    once('club.active ? `current rank no. ${club.rank}`', 'club.rank ? `current rank no. ${club.rank}`')
    once('club.active ? "Current" : "Historical"', 'club.reserve ? "Reserve team" : club.rank ? "Current" : club.active ? "Unranked" : "Historical"')
    once('Club, nation and confederation all matter.', 'How clubs are compared')
    once('  const rating = (value) => {', '  const rating = (value) => {\n    if (value == null) return "—";')
    once('  const number = (value, digits = 0) => {', '  const number = (value, digits = 0) => {\n    if (value == null) return "—";')
    once('>Nations</button>', '>Archived nation ratings</button>')
    once('<p class="eyebrow">Opening of each year</p><h2>Rating histories</h2>',
         '<p class="eyebrow">Archived estimates at the opening of each year</p><h2>Rating histories</h2>')
    once('How the hierarchy works →','How the ratings work →')
    old='Peaks are estimates after a match; match strength and upset probabilities use estimates before it. The rating reference and data coverage change over history, so this list does not establish the greatest team across eras.'
    once(old, '')
    once('      target.innerHTML = `${recordDefinitionHTML(definition)}<div id="record-results"></div>`;', '''      const isPeaks = name === "peaks";
      content.querySelector(".page-heading .lede").textContent = isPeaks
        ? "A peak is a club’s highest rating relative to the top ten at the time."
        : "Match records and year-opening rankings use archived estimates.";
      const introduction = isPeaks
        ? '<p><a href="world/NFElo_Historical_Club_Peaks.html">Search all club peaks →</a></p>'
        : recordDefinitionHTML(definition);
      target.innerHTML = `${introduction}<div id="record-results"></div>`;''')
    once('peakRecordsHTML(records.peaks)', 'peakRecordsHTML(records.peaks.slice(0,250))')
    once('<div><dt>Producing result</dt>', '<div><dt>Match on peak date</dt>')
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


def publish(site, world, state, clubs, history, offsets, cov, sync, db=None, source_parts=None):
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
    if db is None:
        raise ValueError('Current ranking requires a dated match ledger')
    table=state.table(clubs,offsets,cov,activity(db,state.through))
    for row in table:
        if row['country']!='brazil' or str(row.get('last',''))[:4]!='2026':
            continue
        key=row['code']
        if key in BR_STATE:
            row.update(tier=None, membership='state_only', membership_year=2026)
        elif key in BR_TIERS:
            row.update(tier=BR_TIERS[key], membership='national', membership_year=2026)
    ranked=sorted((r for r in table if r['rank']),key=lambda r:r['rank'])
    from rank_ranges import ranking_ranges
    uncertainty=ranking_ranges(state,ranked,offsets,cov)
    write(world/'rank-uncertainty.json',uncertainty)
    raw={r['code']:r for r in table}
    top=[]
    for r in ranked:
        o={**by_code.get(r['code'],{}),**r,'mean':r['rating'],'provisional':False}
        top.append(o)
    # Keep historical-only profiles, and route empty alias links to the surviving club.
    redirects={a:b for a,b in {**MERGED,**MODERN,**BR_ALIASES}.items() if a not in raw and b in raw}
    new_catalog=[]
    for code in sorted((set(by_code)|set(raw))-set(redirects)):
        current=raw.get(code)
        if current:
            new_catalog.append({**by_code.get(code,{}),**current,'mean':current['rating'],'provisional':not bool(current['rank'])})
        else:
            new_catalog.append(dict(by_code[code],active=False,provisional=True,rank=None,mean=None,rating=None,se=None))
    packet=matchup_packet(state,table,offsets,cov)
    write(data/'world-forecasts.json',packet)
    forecast,parts=fixture_forecasts(site,state,clubs,offsets,cov)
    for path,rows in parts.items():write(path,rows)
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
    criteria=dict(active_days=ACTIVE_DAYS,minimum_matches=MIN_MATCHES,
                  recent_days=RECENT_DAYS,minimum_recent_matchdays=MIN_RECENT)
    write(data/'rankings.json',dict(**criteria,clubs=top))
    write(data/'clubs.json',dict(clubs=new_catalog))
    meta=read(data/'meta.json')
    meta.update(world_model='regional-clubs-1',model_version='Regional club ratings',results_through=state.through,
                **criteria,club_redirects=redirects,active_clubs=len(ranked),rated_clubs=len(new_catalog),world_estimated_clubs=len(table),matches=sync['upstream_matches'],
                world_training_results=fit_matches,world_retained_matches=sync['matches'],fixtures=len(forecast))
    meta['world_parameters']=dict(home_advantage_domestic=45,home_advantage_cross_border=80,draw_peak=.285)
    bootstrap.update(meta=meta,top=top[:20]);write(data/'meta.json',meta);write(data/'bootstrap.json',bootstrap)
    definition=read(world/'peak-records.json');records=read(data/'records.json')
    records['peaks']=definition['peaks'];records['definitions']['peaks']=definition['rules'];write(data/'records.json',records)
    if db is not None:
        reconcile_recent_results(data, db)
        if source_parts is None:
            publish_reviewed_histories(data, db)
        else:
            release = read(world/'generation.json')
            publish_history_revisions(data, db, source_parts, {k: release[k] for k in ('model','upstream','overlay')})
    publish_club_profiles(data)
    method=(HERE/'method.html').read_text().replace('@@DATE@@',state.through)
    for key,cut in [('england','20'),('south_america','50')]:
        group=uncertainty['counts'][key].get(cut)
        if group:
            lo,hi=group['range80']
            label=f"{group['ranked']} (80% range {lo}–{hi})"
            method=method.replace('@@'+key+'@@', label)
    write(data/'world-method.json',dict(html=method))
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
