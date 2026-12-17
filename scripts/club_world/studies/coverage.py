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
    for q in ["select m.day,h.name,a.name,h.code,a.code,m.home_goals,m.away_goals,m.source_ref,m.kind from matches m join clubs h on h.club=home join clubs a on a.club=away where m.day>='2026-01-01' and (h.code in ('c189c10b5a743','ca79f6ffd46d9','c94d1fea8fb2f','cdf8f0d60837a') or a.code in ('c189c10b5a743','ca79f6ffd46d9','c94d1fea8fb2f','cdf8f0d60837a')) and m.kind not in ('league','state') order by 1"]:
        for x in c.sql(q).fetchall():print('EXISTING',*x)
    for r in c.sql("""select home,away,day,h.name,a.name,m.competition from matches m join clubs h on h.club=home join clubs a on a.club=away where h.code='c189c10b5a743' or a.code='c189c10b5a743'""").fetchall():print("BENT",r)
    c.close()
    prior={sid:json.loads(p) for sid,p in db.execute("select source,payload from raw_routes")}
    for sid,rows in prior.items():
        labels=set()
        for row in rows:
            for k in ('home','away'):
                i=str(row.get(k+'_id'))
                if sid.startswith('espn-') and i in ('131683','19962','131685','131677','133215','133118','133113','133111','133108'):
                    print('DETAIL',sid,row['id'],row.get('kickoff'),row.get('home_name'),row.get('away_name'),row.get('home_goals'),row.get('away_goals'))
                if not sid.startswith('fotmob-'):continue
                l=row.get(k+'_name') or ''
                if any(sub in l.lower() for sub in ('recoleta','al ula','al-ula','alula','inter palmira','internacional fc','palmira','al buk','al-buk',"al ta'ee",'al jandal','al-jandal','al-adal','al adal','quind','san marcos','curic','al-tai','copiap','bentiu','rouge','al-ghazal','atletico fc','atlético fc','udib','al-tai ','al tai ','al taee','gv san','nairobi united')):
                    bind=db.execute('SELECT club FROM provider_clubs WHERE provider=? AND id=?',('fotmob',i)).fetchone()
                    labels.add((i,l,bind))
        if labels:print('LABELS',sid,labels)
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
    by_key=defaultdict(list)
    for sid,mat in obs:
        if mat['lifecycle']=='result':
            by_key[(mat['date'],mat['home'],mat['away'])].append((sid, mat.get('status'),mat.get('neutral'),mat.get('leg'),mat.get('kind'),mat.get('home_goals'),mat.get('away_goals')))
    resolver.close()
    changes,fixtures,exceptions,n=v10_live.reconcile(path,free_update.prefer_live_schedules(obs),asof,pending)
    counts=defaultdict(Counter)
    for sid, event in obs:
        if sid.startswith(('espn-bra.copa','espn-afc.','espn-arg.copa','espn-caf.','espn-chi.copa','espn-col.copa')):
            if event.get('lifecycle')=='result' and str(event.get('date'))[:4]=='2026':
                counts[sid]['total']+=1
                if event.get('status') in ('E','P') and event.get('regulation_goals') is None:
                    print('MISSING90',sid,event['id'],event['date'],event['home_name'],event['away_name'],event.get('status'))
    print('TOTALS',dict(counts))
    print('RESULT',len(changes),len(fixtures),len(exceptions),n)
    print('CHANGE',Counter((row or {}).get('source_ref','removed').split(':')[0] for row in changes.values()))
    print('CONFLICT',Counter((e['source'],e['reason']) for e in exceptions if e['source'].startswith(('espn-arg','espn-bra','espn-afc','espn-caf'))))
    by_event={(s,m['id']):m for s,m in obs}
    c=duckdb.connect(str(path),read_only=True)
    for e in exceptions:
        if e['source'].startswith(('espn-arg','espn-bra','espn-chi','espn-chn','espn-afc','espn-caf')):
            r=by_event[e['source'],e['id']]
            if 'conflict' in e['reason'] and 'camp.' not in e['source']:
                print('DISPUTE',r['date'],r['home_name'],r['away_name'],by_key[r['date'],r.get('home'),r.get('away')])
            if 'same_day' in e['reason'] and e['source'].startswith('espn-bra'):
                existing=c.execute('select h.name,a.name,m.day,m.source_ref from matches m join clubs h on h.club=home join clubs a on a.club=away where m.day between ?::date-1 and ?::date+1 and (m.home in (?,?) or m.away in (?,?))',[r['date'],r['date'],r['home'],r['away'],r['home'],r['away']]).fetchall()
                print('SAMEDAY',e['source'],r['date'],r['home_name'],r['away_name'],existing)
        if e['source'].startswith(('espn-arg','espn-bra','espn-chi','espn-chn','espn-afc','espn-caf')) and 'conflict' in e['reason']:print('CONTRADICT',e)
with tempfile.TemporaryDirectory() as work:check(Path(work))
