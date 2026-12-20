import duckdb, json, sqlite3, tempfile, gzip, shutil
import ledger_sync
from pathlib import Path
from collections import Counter
with tempfile.TemporaryDirectory() as work:
    t=Path(work)
    db=t/'review.duckdb'
    report=ledger_sync.build(Path('club-state'),db)
    print("REPORT",report['matches'],report['through'],Counter(r['reason'] for r in report['holds']))
    c=duckdb.connect(str(db))
    c.execute("create view source_clubs as from 'club-state/input/clubs.parquet'")
    c.execute("create view src as select m.* replace(h.code as home,a.code as away),h.name hn,a.name an,h.country hc,a.country ac from read_parquet('club-state/input/matches/**/*.parquet',hive_partitioning=false) m join source_clubs h on h.club=m.home join source_clubs a on a.club=m.away")
    c.execute("create view games as select m.* replace(h.code as home,a.code as away),h.name hn,a.name an,h.country hc,a.country ac from cup_matches_for_rating m join clubs h on h.club=m.home join clubs a on a.club=m.away")
    c.execute("create temp table held(id varchar,reason varchar)")
    if report['holds']:c.executemany("insert into held values (?,?)", [(r['match_id'],r['reason']) for r in report['holds']])
    def rows(q):
        result=c.execute(q)
        return [dict(zip([col[0] for col in result.description],r)) for r in result.fetchall()]
    def log(k,items):
        for r in items:print(k,json.dumps(r,default=str,ensure_ascii=False,separators=(',',':')))
    log('H',rows("select m.*,reason from src m join held on match_id=id order by reason,day"))
    log('C',rows("""select s.match_id hold_id,g.match_id,g.day,g.home,g.away,g.home_goals,g.away_goals,g.competition,g.status,g.source_ref from src s join held on s.match_id=id join games g on g.day=s.day and g.home=s.home and g.away=s.away"""))
    log('R',rows("""select s.match_id hold_id,g.match_id,g.day,g.home,g.away,g.home_goals,g.away_goals,g.competition,g.status,g.leg,g.source_ref from src s join held on s.match_id=id join games g on g.day between s.day-70 and s.day-1 and s.home=g.away and s.away=g.home where s.leg=2 or s.leg is null"""))
    con=sqlite3.connect(str(t/'routes.db'))
    con.close()
    with gzip.open('club-state/observations.sqlite.gz') as f,(t/'routes.db').open('wb') as out:shutil.copyfileobj(f,out)
    con=sqlite3.connect(str(t/'routes.db'))
    refs={r['source_ref'] for r in rows("select source_ref from src join held on match_id=id")}
    target={r.split(':')[0] for r in refs}
    for sid,body in con.execute('select source,payload from raw_routes'):
        if sid in target:
            for e in json.loads(body):
                if sid+':'+e['id'] in refs:log('E',[dict(source=sid,event=e)])
    pids=json.load(open('scripts/v10/competition_members.json'))['brazil_state_only_2026']
    for pid in pids:
        row=con.execute("select club,label from provider_clubs where provider='espn' and id=?",[pid]).fetchone()
        if row:
            print('BR',pid,row,c.execute('select code,name from source_clubs where club=?',[row[0]]).fetchone(),c.execute("select competition,kind,count(*),min(if(home= ?,home_tier,away_tier)),max(if(home=?,home_tier,away_tier)) from read_parquet('club-state/input/matches/**/*.parquet',hive_partitioning=false) where (home=? or away=?) and year(day)=2026 group by all",[row[0]]*4).fetchall())
    log('T',rows("""select m.match_id,m.day,m.hn,m.an,m.home,m.away,m.home_tier,m.away_tier,m.competition,m.kind,m.source_ref from games m where m.day>='2026-01-01' and (m.hc='brazil' or m.ac='brazil') and (m.kind in ('domestic_cup','state','super_cup'))"""))
    log('A',rows("""select a.code,a.name,a.country from read_parquet('scripts/club_world/overlay/ambiguous.parquet') s join clubs a using(code)"""))
    print("ALREADY",len(refs))
