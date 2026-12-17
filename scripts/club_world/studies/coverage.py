"""Dry run of incoming results on the previously committed feed cache."""
from pathlib import Path
import tempfile, sqlite3, shutil, gzip, json, duckdb, sys
from datetime import date
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen,Request
sys.path.insert(0,str(Path('scripts/v10').resolve()))
import free_update, free_sources, v10_live, club_identity

def fetch(source):
    try:
        url=free_sources.ESPN+'/'+source['provider_id']+'/scoreboard?dates=2026&limit=1000'
        payload=json.load(urlopen(Request(url,headers={'User-Agent':'NFElo club coverage test/1.0'}),timeout=20))
        return source['id'],free_sources.espn(payload,source)
    except Exception as e:
        print('ERROR',source['id'],str(e))
        return source['id'],[]

def check(t):
    cfg=json.loads(Path('config/club_sources.json').read_text())
    with gzip.open('club-state/observations.sqlite.gz') as src,(t/'observations.sqlite').open('wb') as dst:shutil.copyfileobj(src,dst)
    db=sqlite3.connect(t/'observations.sqlite')
    path=t/'test.duckdb'
    c=duckdb.connect(str(path))
    c.execute("create view matches as from read_parquet('club-state/input/matches/**/*.parquet',hive_partitioning=false)")
    c.execute("create view clubs as from 'club-state/input/clubs.parquet'")
    print('TIERS',c.sql("""select kind,home_tier,count(*),min(day),max(day) from matches join clubs on club=home where country='brazil' and kind in ('state','domestic_cup') group by all order by 1,2""").fetchall())
    print('LEGACY',c.sql("""select name,code,max(day),arg_max(home_tier,day) from matches join clubs on club=home where country='brazil' and kind='state' and day>'2024-01-01' group by all order by 1""").fetchall()[:70])
    c.close()
    prior={sid:json.loads(p) for sid,p in db.execute("select source,payload from raw_routes")}
    sources=cfg['sources']
    seen={s['id'] for s in sources}
    saved=db.execute("select payload from source_catalogue where id='fotmob'").fetchone()
    if saved:sources.extend([s for s in free_update.from_catalogue(json.loads(saved[0])) if s['id'] not in seen])
    sources.extend(list(free_update.replacement_routes(sources,cfg['league_replacements'])))
    with ThreadPoolExecutor(5) as pool:
        for sid,rows in pool.map(fetch,[s for s in sources if s.get('single_rounds') or s.get('central_rounds')]):
            if rows:prior[sid]=rows
    batches=[(s,prior.get(s['id'],[])) for s in sources]
    resolver=club_identity.Resolver(path,db)
    asof=date(2026,12,17)
    resolver.review_ids(cfg['reviewed_provider_ids'])
    resolver.prepare(batches,asof)
    pending=[r for k,r in resolver.clubs.items() if k not in resolver.original_ids]
    print('NEWCLUBS',len(pending),[r['name'] for r in pending])
    obs=[]
    for src,rows in batches:
        sid=src['id']
        out=[resolver.convert(src,r,asof) for r in rows]
        obs.extend((sid,r) for r in out)
        if sid.startswith(('espn-arg','espn-bra','espn-caf','espn-afc','espn-chi','espn-chn','espn-col','espn-ksa','espn-per','gsa-779','gsa-781')):
            print('HEALTH',sid,Counter(r['lifecycle'] for r in out))
            if sid.startswith(('espn-','gsa-77985','gsa-78169')):
                print('WHY',sid,dict(Counter(r['reasons'][0] for r in out if r['lifecycle']=='unresolved')))
            if not sid.startswith('gsa-'):
                for r in out:
                    if r['lifecycle']=='unresolved' and r.get('status') in ('F','P','E'):
                        print('HOLD',sid,r['date'],r.get('home_name'),r.get('home_id'),r.get('away_name'),r.get('away_id'),r.get('reasons'))
    resolver.close()
    changes,fixtures,exceptions,n=v10_live.reconcile(path,free_update.prefer_live_schedules(obs),asof,pending)
    print('RESULT',len(changes),len(fixtures),len(exceptions),n)
    print('CHANGE',Counter((row or {}).get('source_ref','removed').split(':')[0] for row in changes.values()))
    print('CONFLICT',Counter((e['source'],e['reason']) for e in exceptions if e['source'].startswith(('espn-arg','espn-bra','espn-afc','espn-caf'))))
    for e in exceptions:
        if e['source'].startswith(('espn-arg','espn-bra','espn-chi','espn-chn','espn-afc','espn-caf')) and 'conflict' in e['reason']:print('CONTRADICT',e)
with tempfile.TemporaryDirectory() as work:check(Path(work))
