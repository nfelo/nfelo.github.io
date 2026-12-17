"""Audit the coverage change and published tables, without mutating data."""
from pathlib import Path
import json
import gzip
import sqlite3
import csv
import shutil
import sys
import duckdb
from collections import defaultdict, Counter

data=Path("public/clubs")
tmp=Path('/tmp')
def view(c, name):
    c.execute("create view "+name+" as select * from read_parquet('club-state/input/matches/**/*.parquet',hive_partitioning=false)")

def counters():
    c=duckdb.connect()
    view(c,'current_games')
    c.execute("create view old_games as from '/tmp/previous.parquet'")
    for name in ('old_games','current_games'):
        print('COUNTS', name, c.sql("select count(*), max(day), count(distinct match_id) from "+name).fetchone())
    for name,other in [('current_games','old_games'),('old_games','current_games')]:
        diff=c.sql("select split_part(source_ref,':',1),count(*),min(day)::varchar,max(day)::varchar from "+name+" anti join "+other+" using(match_id) group by 1 order by 2 desc").fetchall()
        print('DIFF',name,json.dumps(diff))
    extra=c.sql("""with old as (select day,home,away,home_goals,away_goals,count(*) as n from old_games group by all),
        updated as (select day,home,away,home_goals,away_goals,count(*) as n from current_games group by all)
        select * from updated u left join old o using(day,home,away,home_goals,away_goals)
        where u.n>1 and u.n>coalesce(o.n,0)""").fetchall()
    print('DUPES',len(extra),extra[:5])
    print('HUB', c.sql("select day,home,away,leg,neutral,status,source_ref from current_games where source_ref like 'espn-afc.%' and day between '2026-04-13' and '2026-04-25' order by day").fetchall())
    old={r['source_key']:r for r in json.loads((tmp/'prior-health.json').read_text())['source_health']}
    rows=json.loads((data/'data/source-health.json').read_text())['source_health']
    for r in rows:
        k=r['source_key']
        if not r['archive_only'] and (k.startswith(('espn-afc','espn-caf','espn-arg','espn-bra','espn-chi','espn-col','espn-ksa','espn-chn','espn-per','gsa-779','gsa-781')) or r['held']!=old.get(k,r)['held']):
            print('HEALTH',k,old.get(k,r)['held'],r['held'],r['normalised_results'],r['health'])
    with gzip.open('club-state/observations.sqlite.gz') as src,(tmp/'check.sqlite').open('wb') as f:shutil.copyfileobj(src,f)
    db=sqlite3.connect(tmp/'check.sqlite')
    issue=defaultdict(Counter)
    for k,raw in db.execute("select source,payload from observations where source like 'espn-%'"):
        r=json.loads(raw)
        if r['lifecycle']=='unresolved' and str(r.get('date'))[:4]=='2026' and r.get('home_goals') is not None and k.startswith(('espn-afc','espn-caf','espn-arg','espn-bra','espn-chi','espn-col','espn-ksa','espn-chn','espn-per')):
            issue[k][r['reasons'][0]]+=1
    for k,v in sorted(issue.items()):print("ISSUE",k,json.dumps(v))
    db.close()

if sys.argv[1]=='before':
    c=duckdb.connect()
    view(c,'old_games')
    c.execute("copy old_games to '/tmp/previous.parquet' (format parquet)")
    shutil.copyfile(data/'data/source-health.json',tmp/'prior-health.json')
elif sys.argv[1]=='after':counters()
else:
    for path in ('current-rankings.csv','historical-peaks.csv'):
        p=next(data.rglob(path))
        rows=list(csv.DictReader(p.open()))
        print('TABLE',path,len(rows),rows[0])
        print('TOP',path,' | '.join(str(r.get('name',r.get('club')))+': '+str(r.get('rating',r.get('peak_rating'))) for r in rows[:20]))
        for i,r in enumerate(rows):
            if r.get('name',r.get('club')) in ('Boca Juniors','River Plate','Rosario Central','Ferro Carril Oeste','Palmeiras','Flamengo','Brighton & Hove Albion','Brentford FC','AFC Bournemouth','Leeds United','Ajax','Kawasaki Frontale','Al Ahly'):
                print('TRACK',path,i+1,r.get('name',r.get('club')),r.get('rating',r.get('peak_rating')))
    print('WORLD', (data/'world/status.json').read_text()[:750])
