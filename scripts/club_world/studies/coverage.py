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
    # Rebuild the reviewed ledger including sidecar evidence and compare exact coverage.
    c.close()
    import cup_evidence
    import ledger_sync as sync
    from ledger_sync import digest
    import csv
    seed=Path('club-state')
    original=t/'old.duckdb'
    old=sync.build(seed,original)
    clone=t/'clone'
    bundle=clone/'input'
    bundle.mkdir(parents=True)
    conn=duckdb.connect()
    conn.execute("create table clubs as from 'club-state/input/clubs.parquet'")
    conn.execute("create table matches as from read_parquet('club-state/input/matches/**/*.parquet',hive_partitioning=false)")
    for name,rows in [('clubs', pending),('matches',[r for r in changes.values() if r])]:
        if name=='matches':
            conn.execute("delete from matches where match_id in (select unnest(?))",[list(changes)])
        names=[r[0] for r in conn.sql('describe '+name).fetchall()]
        if rows:
            conn.executemany("insert into "+name+" values ("+','.join('?' for _ in names)+")",[[r[k] for k in names] for r in rows])
    ev=cup_evidence.checked_scores(obs,conn)
    print('PHASES',sum('phase_outcome' in r for r in ev.values()),len(ev))
    (clone/'cup-evidence.json').write_text(json.dumps(ev))
    sums={'cup-evidence.json':digest(clone/'cup-evidence.json')}
    tables={}
    for name in ['clubs','matches']:
        fn='input/'+name+'.parquet'
        conn.execute(f"copy {name} to '{clone/fn}' (format parquet)")
        sums[fn]=digest(clone/fn)
        tables[name]={'files':[fn],'signature':{'count':conn.sql('from '+name+' select count(*)').fetchone()[0]}}
    (clone/'MANIFEST.json').write_text(json.dumps({'tables':{'input':tables}}))
    sums['MANIFEST.json']=digest(clone/'MANIFEST.json')
    (clone/'CHECKSUMS.json').write_text(json.dumps(sums))
    new=t/'updated.duckdb'
    info=sync.build(clone,new)
    print('REVIEWED',info['matches'],old['matches'],info['matches']-old['matches'],len(info['holds']),len(old['holds']))
    conn.execute(f"attach '{new}' as revised (read_only)")
    conn.execute(f"attach '{original}' as prior (read_only)")
    for catalog in ['prior','revised']:
        conn.execute(f"""create view {catalog}_games as select m.* exclude(home,away),h.code as home,a.code as away,h.name hn,a.name an
                         from {catalog}.cup_matches_for_rating m join {catalog}.clubs h on h.club=m.home
                         join {catalog}.clubs a on a.club=m.away where m.day between date '2026-01-01' and date '2026-12-17'""")
        print('BYCOMP',catalog,conn.sql(f"""select competition,count(*) from {catalog}_games
          where lower(competition) similar to '.*(brasil|brazil|argentin|afc |caf |copa chile|copa colombia|african|intercontinent).*'
          group by 1 order by 1""").fetchall())
        print('PAL',catalog,conn.sql(f"""select day::varchar,hn,an,home_goals,away_goals,leg from {catalog}_games
           where (hn='Palmeiras' or an='Palmeiras') and kind in ('domestic_cup','global','intercontinental') order by day""").fetchall())
    print('DOUBLES',conn.sql("""with old as (select day,home,away, count(*) n from prior_games group by all),
        updated as (select day,home,away, count(*) n from revised_games group by all) select day::varchar,home,away,u.n from updated u left join old o using(day,home,away) where u.n>1 and u.n>coalesce(o.n,0)""").fetchall()[:15])
    print("RETENTION",conn.sql("""select count(*) from prior_games anti join revised_games using(match_id)""").fetchone())
    print("MISSING",conn.sql("""select m.day::varchar,m.source_ref,h.name,a.name,m.status,m.leg from matches m join clubs h on h.club=m.home join clubs a on a.club=m.away
      anti join revised_games r using(match_id)
      where m.day>='2026-01-01' and (lower(m.competition) similar to '.*(copa do brasil|copa argentina|afc champions|caf |copa chile|copa colombia).*' or m.source_ref like 'espn-afc%')""").fetchall()[:45])
    holds={r['match_id']:r['reason'] for r in info['holds']}
    for g in conn.sql("""select m.match_id,m.day::varchar,m.source_ref,h.code,h.name,a.code,a.name,m.status,m.leg,m.home_goals,m.away_goals from matches m join clubs h on h.club=m.home join clubs a on a.club=m.away
      anti join revised_games r using(match_id)
      where m.day>='2026-01-01' and (lower(m.competition) similar to '.*(copa do brasil|copa argentina|afc champions|caf |copa chile|copa colombia).*' or m.source_ref like 'espn-afc%')""").fetchall():
        print('OUTWHY',g,holds.get(g[0]),ev.get(g[0]))
    print('OLDGONE',conn.sql("""select day::varchar,source_ref,competition,hn,an,home_goals,away_goals from prior_games anti join revised_games using(match_id)""").fetchall())
    for sid,r in obs:
        if str(r.get("id")) in ["401863526","401845538"] or (sid.startswith("espn-afc") and str(r.get('home_id'))=='17629'): print('SCORES',sid,r)
    print('GONE201',conn.sql("""select p.day::varchar,p.hn,p.an,p.home_goals,p.away_goals,r.home_goals,r.away_goals,r.status,r.source_ref from (select * from prior_games anti join revised_games using(match_id)) p left join revised_games r on p.home=r.home and p.away=r.away and p.kind=r.kind and abs(p.day-r.day)<=1""").fetchall())
    print('VITAL',conn.sql("""select home,away,source_ref,rating_outcome from revised_games where source_ref in ('espn-bra.copa_do_brazil:401863526','espn-arg.copa:401845538')""").fetchall())
    print("ARGAET",conn.sql("""select day::varchar,source_ref,hn,an,home_goals,away_goals,status,rating_outcome,signed_home_advantage from revised_games where source_ref in ('espn-arg.1:401871437','espn-arg.1:401872291','espn-arg.1:401872179','espn-arg.1:401933756','espn-arg.1:401936657','espn-arg.supercopa:401875813') order by 1""").fetchall())
    print("STATES",conn.sql("""select day::varchar,source_ref,hn,an,home_goals,away_goals,status,rating_outcome from revised_games where kind='state' and status='P' and day<'2026-04-01' order by 1""").fetchall())
    for item in info["holds"]:
        if 'changed knockout' in item["reason"]:
            print("HANG",item['match_id'],ev.get(item['match_id']))
    print("HOLDINFO",Counter(r['reason'] for r in info['holds']))
    print("ADDED",conn.sql("""select competition,count(*) from revised_games anti join prior_games using(match_id) group by 1 order by 2 desc limit 35""").fetchall())
    print("DATEBINS",conn.sql("""select year(m.day),count(*) from revised.matches m anti join prior.matches p using(match_id) group by 1 order by 1""").fetchall())
    print("HUB",conn.sql("""select day::varchar,hn,an,signed_home_advantage,source_ref,rating_outcome from revised_games where day between '2026-04-13' and '2026-04-25' and lower(competition) like '%afc champions%' order by day""").fetchall())
    conn.close()
with tempfile.TemporaryDirectory() as work:check(Path(work))
