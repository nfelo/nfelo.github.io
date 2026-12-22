"""Persistent wider-source scheduler used by the actual club updater."""
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
import v10_live as live
from free_sources import FOTMOB,ESPN,fotmob,load_route
from club_identity import Resolver
from source_registry import from_catalogue

def discovered_routes(connection, fetcher, clock, days, health):
    saved = connection.execute("SELECT payload,checked_at FROM source_catalogue WHERE id='fotmob'").fetchone()
    if saved and (clock - datetime.fromisoformat(saved[1])).days < days:
        return from_catalogue(json.loads(saved[0]))
    try:
        catalogue = fetcher.get(FOTMOB + '/allLeagues')
        routes = from_catalogue(catalogue)
        if not routes:
            raise ValueError('League catalogue contained no supported competitions')
    except Exception as error:
        health.append(dict(source='fotmob-catalogue', status='stale' if saved else 'unavailable', error=str(error)))
        return from_catalogue(json.loads(saved[0])) if saved else []
    connection.execute('INSERT OR REPLACE INTO source_catalogue VALUES(?,?,?)',
                       ('fotmob', json.dumps(catalogue), clock.isoformat()))
    connection.commit()
    return routes


def replacement_routes(sources, mapping):
    """Each reviewed season URL inherits the corresponding league's tier and scope."""
    by_id = {s['id']:s for s in sources}
    seen = set(by_id)
    for key, urls in mapping.items():
        prior = by_id[key]
        if prior['provider'] != 'fotmob' or prior['kind'] != 'league' or not prior.get('tier'):
            raise ValueError('invalid_replacement_scope:' + key)
        for url in urls:
            pid = url.rstrip('/').split('/')[-1]
            sid = 'gsa-' + pid
            if not url.startswith('https://globalsportsarchive.com/en/soccer/competition/') or not pid.isdigit() or sid in seen:
                raise ValueError('invalid_replacement_url:' + url)
            seen.add(sid)
            yield dict(prior, id=sid, provider='gsa', provider_id=pid, url=url,
                       replaces=key, rounds_per_refresh=4, refresh_hours=6)


def prefer_live_schedules(observations):
    """An archived listing must not withdraw a final or duplicate a rescheduled fixture."""
    from collections import defaultdict
    from datetime import date
    live_days = defaultdict(set)
    def key(row):
        return row['competition_key'],row['home'],row['away']
    for sid,row in observations:
        if sid.startswith('fotmob-') or row['lifecycle'] not in ('fixture','result','withdrawn','in_progress'):
            continue
        if row.get('date') and all(k in row for k in ('competition_key','home','away')):
            live_days[key(row)].add(date.fromisoformat(row['date']))
    selected=[]
    for sid,row in observations:
        if sid.startswith('fotmob-'):
            if row['lifecycle'] in ('withdrawn','in_progress'):
                continue
            if row['lifecycle']=='fixture':
                day=date.fromisoformat(row['date'])
                tolerance=7 if row.get('kind')=='league' else 0
                if any(abs((other-day).days)<=tolerance for other in live_days.get(key(row),())):
                    continue
        selected.append((sid,row))
    return selected


def refresh_due(source,checked_at,clock):
 """A full league day must not wait behind yesterday's afternoon snapshot."""
 hours=source.get('refresh_hours',20)
 if source['provider']=='espn':
  hours=min(6,hours)
  if checked_at.date()<clock.date():return True
 return (clock-checked_at).total_seconds()>=3600*hours


def collect(root,config,as_of,fetcher=None,bootstrap=True):
 c=live.state_db(root);f=fetcher or live.Fetcher(root,c,config.get('http_timeout',20));health=[];batches=[]
 c.executescript('CREATE TABLE IF NOT EXISTS source_fetch_reports(source TEXT PRIMARY KEY,payload TEXT); CREATE TABLE IF NOT EXISTS raw_routes(source TEXT PRIMARY KEY,payload TEXT,checked_at TEXT); CREATE TABLE IF NOT EXISTS source_catalogue(id TEXT PRIMARY KEY,payload TEXT,checked_at TEXT);')
 sources=[dict(x) for x in config['sources']];clock=datetime.now(timezone.utc)
 # Discovery runs weekly. Existing reviewed competition scope is preserved;
 # new unsupported types stay outside the enabled set.
 archive=config.get('fotmob_archive_only',False)
 if archive:
  saved=c.execute("SELECT payload FROM source_catalogue WHERE id='fotmob'").fetchone()
  known={x['id'] for x in sources}
  if saved:sources += [s for s in from_catalogue(json.loads(saved[0])) if s['id'] not in known]
 elif config.get('discover',True):
  known={x['id'] for x in sources}
  sources += [x for x in discovered_routes(c,f,clock,config.get('discovery_days',7),health) if x['id'] not in known]
 sources += list(replacement_routes(sources,config.get('league_replacements',{})))
 due=[]
 parser_sha=live.file_sha(live.HERE/'free_sources.py')+live.file_sha(live.HERE/'wider_sources.py')
 for s in sources:
  saved=c.execute('SELECT payload,checked_at FROM raw_routes WHERE source=?',(s['id'],)).fetchone()
  parser=c.execute('SELECT payload FROM source_catalogue WHERE id=?',(s['id']+'-parser',)).fetchone()
  refresh=not saved or not parser or parser[0]!=parser_sha or refresh_due(s,datetime.fromisoformat(saved[1]),clock)
  if s['provider']=='gsa':
   retry=c.execute('SELECT 1 FROM source_catalogue WHERE id=?',(s['id']+'-retry',)).fetchone()
   refresh=refresh or bool(retry)
  if archive and s['provider']=='fotmob':refresh=False
  due.append((s,saved,refresh))
 if fetcher is None:
  urls=[FOTMOB+'/leagues?id='+s['provider_id'] if s['provider']=='fotmob' else ESPN+'/'+s['provider_id']+'/scoreboard?dates='+str(as_of.year)+'&limit=1000' for s,_,refresh in due if refresh and s['provider'] in ('fotmob','espn')]
  f.prefetch(urls,workers=4)
 for s,saved,refresh in due:
  old=json.loads(saved[0]) if saved else None
  if archive and s['provider']=='fotmob':
   if s['id']=='fotmob-10074':
    from cup_brackets import hong_kong_draw
    records=c.execute("SELECT payload FROM observations WHERE source=? ORDER BY event_id",(s['id'],))
    current={r['id'] for r in old or []}
    old=(old or [])+[r for r in hong_kong_draw(json.loads(p) for p, in records) if r['id'] not in current]
   health.append(dict(source=s['id'],archive_only=True,status='archived' if saved else 'unavailable',rows=len(old or []),
                      last_success=saved[1] if saved else None,
                      error=None if saved else 'No saved records for this retired feed'))
   batches.append((s,old or []))
   continue
  try:
   if refresh:
    boot=c.execute('SELECT payload FROM source_catalogue WHERE id=?',(s['id']+'-bootstrap',)).fetchone()
    if s.get('bracket'):
     from cup_brackets import bracket
     rows=bracket(s,f,as_of,old or [])
    elif s['provider']=='gsa':
     from wider_sources import collect_gsa
     rows=collect_gsa(s,f,as_of,c,old or [])
    else:rows=load_route(s,f,as_of,bootstrap=bootstrap and (not boot or boot[0]!=str(as_of.year)))
    if not s.get('_warnings'):c.execute('INSERT OR REPLACE INTO source_catalogue VALUES(?,?,?)',(s['id']+'-bootstrap',str(as_of.year),clock.isoformat()))
    # Seasons roll over: a smaller current season is legitimate. Only compare
    # a like-for-like season snapshot; never erase omitted observations.
    if old and rows and {r.get('season') for r in rows}=={r.get('season') for r in old} and len(rows)<len(old)*.5:raise ValueError('unexpected_source_contraction')
    c.execute('INSERT OR REPLACE INTO raw_routes VALUES(?,?,?)',(s['id'],json.dumps(rows),clock.isoformat()));c.execute('INSERT OR REPLACE INTO source_catalogue VALUES(?,?,?)',(s['id']+'-parser',parser_sha,clock.isoformat()));c.commit()
    c.execute('INSERT OR REPLACE INTO source_fetch_reports VALUES(?,?)',(s['id'],json.dumps({'_warnings':s.get('_warnings',[]),'_backfill':s.get('_backfill')})));c.commit()
   else:
    rows=old
    report=c.execute('SELECT payload FROM source_fetch_reports WHERE source=?',(s['id'],)).fetchone()
    if report:s.update(json.loads(report[0]))
   health.append(dict(source=s['id'],status='retrieved' if refresh else 'cached',rows=len(rows),last_success=clock.isoformat() if refresh else saved[1],archive_warnings=s.get('_warnings',[]),backfill=s.get('_backfill')))
  except Exception as e:
   rows=old or [];health.append(dict(source=s['id'],status='stale' if saved else 'unavailable',rows=len(rows),last_success=saved[1] if saved else None,error=str(e)))
  if s['provider']=='gsa' and refresh:
   marker=s['id']+'-retry'
   if health[-1]['status'] in ('stale','unavailable') or s.get('_retry'):
    c.execute('INSERT OR REPLACE INTO source_catalogue VALUES(?,?,?)',(marker,'1',clock.isoformat()))
   else:c.execute('DELETE FROM source_catalogue WHERE id=?',(marker,))
   c.commit()
  batches.append((s,rows))
 # A small dated feed updates active FotMob competitions between season scans.
 # Carry the cached season and bracket context forward for daily observations.
 if not archive and config.get('daily',True):
  by_id={str(s['provider_id']):(s,rows) for s,rows in batches if s['provider']=='fotmob'}
  for offset in range(-config.get('daily_lookback_days',3),2):
   day=as_of+timedelta(days=offset)
   try:
    payload=f.get(FOTMOB+'/matches?date='+day.strftime('%Y%m%d'))
    if not isinstance(payload.get('leagues'),list):raise ValueError('daily_schema_changed')
    for league in payload['leagues']:
     pair=by_id.get(str(league.get('primaryId') or league.get('id')))
     if not pair:continue
     s,rows=pair;known={r['id']:r for r in rows};season=max((r.get('season') or as_of.year for r in rows),default=as_of.year)
     matches=[dict(m,roundName=m.get('tournamentStage','')) for m in league.get('matches',[])]
     fresh=fotmob({'details':{'id':s['provider_id'],'gender':'male','name':s['competition'],'selectedSeason':str(season)},'fixtures':{'allMatches':matches}},s)
     for r in fresh:
      old=known.get(r['id'],{})
      for k in ('season','season_label','leg','tie_round','round_name','aggregate_before_home','aggregate_after_home'):
       if old.get(k) is not None:r[k]=old[k]
      known[r['id']]=r
     rows[:]=list(known.values())
   except Exception as e:health.append(dict(source='fotmob-daily-'+str(day),status='unavailable',error=str(e)))
 resolver=Resolver(root/live.read_json(root/'current.json')['input'],c)
 try:
  resolver.review_ids(config.get('reviewed_provider_ids',[]))
  resolver.prepare(batches,as_of)
  live.atomic(root/'pending_clubs.json',[r for club,r in sorted(resolver.clubs.items()) if club not in resolver.original_ids])
  for s,rows in batches:
   result=[]
   for raw in rows:
    r=resolver.convert(s,raw,as_of)
    # Retain historical results for corrections, but don't export distant
    # future fixture lists or year-old postponed schedules as upcoming.
    if r.get('date') and r['date']>str(as_of+timedelta(days=35)):continue
    result.append(r);p=live.encoded(r);c.execute('INSERT OR REPLACE INTO observations VALUES(?,?,?,?,?)',(s['id'],r['id'],p.decode(),live.digest(p),live.now()))
   h=next(x for x in health if x['source']==s['id']);h['normalised_results']=sum(r['lifecycle']=='result' for r in result);h['held']=sum(r['lifecycle']=='unresolved' for r in result)
   h['competition']=' · '.join(filter(None,[s.get('country'),s['competition']]))
   if s.get('replaces'):h['replaces']=s['replaces']
   h['latest_result']=max((r['date'] for r in result if r['lifecycle']=='result'),default=None)
   h['next_fixture']=min((r['date'] for r in result if r['lifecycle']=='fixture' and r.get('date') and r['date']>=str(as_of)),default=None)
   if h['status'] in ('retrieved','cached'):h['status']='partial' if h['held'] or h.get('archive_warnings') else 'healthy' if result else 'empty'
  c.commit()
  enabled={s['id'] for s,_ in batches}
  obs=[(sid,json.loads(p)) for sid,p in c.execute('SELECT source,payload FROM observations ORDER BY source,event_id') if sid in enabled]
  from reviewed_playoffs import apply,ROUTES
  apply(obs)
  for item in health:
   if item['source'] in ROUTES:
    rows=[r for sid,r in obs if sid==item['source']]
    item['normalised_results']=sum(r['lifecycle']=='result' for r in rows)
    item['held']=sum(r['lifecycle']=='unresolved' for r in rows)
    if item['status'] in ('healthy','partial'):
     item['status']='partial' if item['held'] or item.get('archive_warnings') else 'healthy'
  if archive:obs=prefer_live_schedules(obs)
  transport={'http_requests':f.requests,'unchanged_responses':f.unchanged}
  if isinstance(f,live.Fetcher):
   transport.update(html_retries=f.html_retries,html_recovered=f.html_recovered)
  return obs,health,transport
 finally:resolver.close();c.close()
